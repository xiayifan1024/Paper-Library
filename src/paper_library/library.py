"""Catalog operations, optimistic checks and crash recovery."""

import copy
import json
import os
from pathlib import Path
import shutil
from urllib.parse import urlsplit

from . import DATA
from .importer import ImportPlanner
from .inventory import discover, scan
from .migration import is_direct_pdf_path, legacy_readme_status, migrate
from .planner import Planner
from .storage import (
    CATALOG, INBOX, atomic_write, digest, encode, file_hash, fingerprint,
    reserved_root_name,
)
from .validation import validate


def read_catalog(storage):
    try:
        return storage.path(CATALOG).read_bytes()
    except FileNotFoundError:
        return None


def base_hash(raw):
    return digest(raw) if raw is not None else None


def plan_diagnostics(plan):
    """Extract the same completeness and notice fields on every return path."""
    result = {}
    for key in ("incomplete", "notices"):
        if plan.get(key):
            result[key] = plan[key]
    if plan.get("incomplete"):
        result["issues"] = [
            f"{item['path']}: {item['reason']}" for item in plan["incomplete"]]
    return result


def verify_copy(path, expected):
    if fingerprint(path)["state"] != "local" or file_hash(path) != expected:
        raise ValueError(f"文件内容变化，保留双方 {path}")


class PaperLibrary:
    """All catalog changes pass through the same immutable local plan."""

    def __init__(self, storage):
        self.storage = storage
        self.pending = storage.work / "pending.json"
        self.reload()

    def reload(self):
        self.raw = read_catalog(self.storage)
        self.data = None
        if self.raw is not None:
            self.data = json.loads(self.raw)
            validate(self.storage, self.data)

    def require_data(self):
        if self.data is None:
            raise ValueError("缺少 library.json，请先迁移或初始化")
        return self.data

    def get_paper(self, paper_id):
        for paper in self.require_data()["papers"]:
            if paper["id"] == paper_id:
                return paper
        raise ValueError(f"找不到论文 {paper_id}")

    def open_pdf(self, paper_id, index=0):
        files = self.get_paper(paper_id)["files"]
        if not 0 <= index < len(files):
            raise ValueError("PDF 版本不存在")
        return self.storage.open_file(files[index]["path"])

    def save_plan(self, data, results, sources=None, copies=None, report=None,
                  directories=None, setup=False, incomplete=None, notices=None,
                  inplace_hashes=None):
        """Persist the reviewed bytes outside the library, addressed by digest."""
        unchanged = data == self.data
        if self.data is None or not unchanged:
            self._ensure_page_replaceable()
        revision = self.data["revision"] if self.data else 0
        data["revision"] = revision + int(not unchanged)
        validate(self.storage, data)
        plan = {"base_revision": revision, "base_sha256": base_hash(self.raw),
                "results": results, "sources": sources or {}, "copies": copies or [],
                "migration": report, "catalog": data}
        if directories is not None:
            plan["directories"] = list(directories)
        if setup:
            plan["setup"] = True
        if incomplete:
            plan["incomplete"] = list(incomplete)
        if notices:
            plan["notices"] = list(notices)
        if inplace_hashes:
            plan["inplace_hashes"] = dict(inplace_hashes)
        raw = encode(plan)
        plans = self.storage.work / "plans"
        plans.mkdir(parents=True, exist_ok=True)
        path = plans / (digest(raw) + ".json")
        atomic_write(path, raw)
        return path

    def _ensure_page_replaceable(self):
        from .render import ensure_page_replaceable
        ensure_page_replaceable(self.storage, self.data)

    def initialize(self):
        if self.data is not None:
            raise ValueError("目录已存在")
        folders = discover(self.storage)
        if not folders or not self.storage.path(INBOX).is_dir():
            raise ValueError(f"请先创建 {INBOX} 和至少一个编号分类目录")
        if scan(self.storage, None)["archive"]:
            raise ValueError("发现存量 PDF，请使用 migrate")
        data = {"revision": 0, "schema_version": 1, "papers": [],
                "notes": [], "collections": folders}
        return self.apply(self.save_plan(data, [{"action": "init"}]))

    def initialize_at(self):
        """Initialize an explicitly named directory without changing config."""
        if self.data is not None:
            result = {"state": "existing", "revision": self.data["revision"],
                      "hint": "已有论文库，未重置。增量导入请运行 papers plan-import。"}
            if self.pending.exists():
                result["hint"] = "上次提交未完成，请先运行 papers recover。"
                result["pending"] = True
            return result
        if self.pending.exists():
            raise ValueError("上次提交未完成，请先执行 papers recover")
        path, _ = self.plan_import()
        return self.apply(path)

    def migration_plan(self):
        if self.data is not None:
            raise ValueError("已有目录，无法重复迁移")
        kind, detail = legacy_readme_status(self.storage)
        if kind == "missing":
            raise ValueError(
                "未找到 README.md，无法迁移；保留现有文件，"
                "普通目录请用 papers init 或 plan-import 原地登记")
        if kind == "unreadable":
            raise ValueError(
                f"{detail}。README.md 原文件未改。普通目录请保留它并用 "
                "papers init 或 plan-import 原地登记；确需迁移旧清单时，"
                "请先备份并转换为 UTF-8")
        if kind != "legacy":
            raise ValueError(
                f"未识别到旧版 README 清单：{detail}。README.md 原文件保留。"
                "普通目录请直接原地登记（papers init 或 plan-import），"
                "无需改名或删除 README")
        data, report = migrate(self.storage)
        if report["issues"]:
            return None, report
        sources = {f["path"]: fingerprint(self.storage.path(f["path"]))
                   for p in data["papers"] for f in p["files"]}
        sources.update({n["path"]: fingerprint(self.storage.path(n["path"]))
                        for n in data["notes"]})
        path = self.save_plan(data, [{"action": "migrate"}], sources, report=report)
        return path, report

    def plan_import(self, choices=None):
        """Plan additions for unregistered PDFs without moving any original."""
        notices = []
        if self.data is None:
            kind, detail = legacy_readme_status(self.storage)
            if kind == "legacy":
                raise ValueError(
                    "检测到旧版 README 清单，请使用 papers --root <库根> migrate 迁移")
            if kind == "ordinary":
                notices.append({
                    "code": "readme_preserved", "path": "README.md",
                    "message": (
                        f"{detail}；README.md 原样保留，可继续用 papers plan-import "
                        "或 papers init 原地登记。若确属旧清单，请先备份并核对"
                        "编号分类后运行 migrate。"),
                })
            elif kind == "unreadable":
                notices.append({
                    "code": "readme_unreadable", "path": "README.md",
                    "message": (
                        f"{detail}；README.md 原样保留，继续按普通说明原地登记，"
                        "可用 papers init 或 plan-import。若它是旧清单，请先备份"
                        "并转换为 UTF-8 后再运行 migrate。"),
                })
        setup = self.data is None
        planner = ImportPlanner(self.storage, self.data, choices, notices)
        data, results, sources, directories = planner.run()
        path = self.save_plan(data, results, sources, directories=directories,
                              setup=setup, incomplete=planner.incomplete,
                              notices=planner.notices,
                              inplace_hashes=planner.added_hashes)
        return path, results

    def plan(self, proposals):
        planner = Planner(self.storage, self.require_data())
        planner.run(proposals)
        return self.save_plan(planner.data, planner.results, planner.sources,
                              planner.copies), planner.results

    def plan_links(self, proposals):
        """Plan verified links for existing papers without replacing edits."""
        if not isinstance(proposals, list) or not proposals:
            raise ValueError("需要非空的链接提议数组")
        data = copy.deepcopy(self.require_data())
        papers = {paper["id"]: paper for paper in data["papers"]}
        results = []
        seen = set()
        for item in proposals:
            if not isinstance(item, dict) or set(item) != {
                    "paper_id", "links", "evidence"}:
                raise ValueError("每条提议需要 paper_id、links 和 evidence")
            paper_id = item["paper_id"]
            links = item["links"]
            evidence = item["evidence"]
            if not isinstance(paper_id, str) or paper_id not in papers or paper_id in seen:
                raise ValueError(f"论文 ID 不存在或重复 {paper_id}")
            seen.add(paper_id)
            if (not isinstance(links, dict) or not links or
                    links.keys() - {"paper", "project"} or
                    not isinstance(evidence, str) or not evidence.strip()):
                raise ValueError(f"链接或依据无效 {paper_id}")
            paper = papers[paper_id]
            saved = paper.setdefault("links", {})
            for key, url in links.items():
                if (not isinstance(url, str) or "\\" in url or
                        any(c.isspace() or not c.isprintable() for c in url)):
                    raise ValueError(f"网址格式错误 {paper_id}")
                parsed = urlsplit(url)
                if (parsed.scheme not in {"http", "https"} or not parsed.hostname
                        or parsed.username is not None or parsed.port == 0):
                    raise ValueError(f"网址格式错误 {paper_id}")
                action = "add"
                if key in saved:
                    action = "skip" if saved[key] == url else "review"
                results.append({
                    "id": paper_id, "title": paper["title"], "field": key,
                    "action": action, "existing": saved.get(key), "url": url,
                    "evidence": evidence,
                })
                if action == "add":
                    saved[key] = url
        return self.save_plan(data, results), results

    def update_status(self, paper_id, status):
        data = copy.deepcopy(self.require_data())
        paper = self.get_paper(paper_id)
        data["papers"][self.data["papers"].index(paper)]["reading_status"] = status
        return self.apply(self.save_plan(
            data, [{"action": "status", "id": paper_id, "status": status}]))

    def plan_status(self, proposals):
        """Preview a batch of ID-based status changes in one catalog plan."""
        if not isinstance(proposals, list):
            raise ValueError("状态提议文件应为 JSON 数组")
        allowed = {"paper_id", "expected_status", "status", "rule"}
        states = {"unknown", "unread", "reading", "skimmed", "read"}
        data = copy.deepcopy(self.require_data())
        positions = {paper["id"]: index
                     for index, paper in enumerate(data["papers"])}
        normalized = []
        counts = {}
        for item in proposals:
            if isinstance(item, dict) and isinstance(item.get("paper_id"), str):
                key = item["paper_id"]
                counts[key] = counts.get(key, 0) + 1
        for index, item in enumerate(proposals):
            if not isinstance(item, dict):
                normalized.append((None, {"index": index, "action": "review",
                                          "reason": "提案应为对象"}))
                continue
            paper_id = item.get("paper_id")
            if set(item) != allowed:
                reason = "需要且只接受 paper_id、expected_status、status、rule"
            elif not isinstance(paper_id, str) or not paper_id:
                reason = "论文 ID 无效"
            elif counts.get(paper_id, 0) > 1:
                reason = "同一论文存在重复或矛盾提案"
            elif paper_id not in positions:
                reason = "无法定位论文"
            elif (not isinstance(item["expected_status"], str)
                  or not isinstance(item["status"], str)
                  or item["expected_status"] not in states
                  or item["status"] not in states):
                reason = "阅读状态无效"
            elif not isinstance(item["rule"], str) or not item["rule"].strip():
                reason = "请用 rule 说明指令来源"
            else:
                reason = None
            if reason:
                normalized.append((None, {"paper_id": paper_id,
                                          "action": "review", "reason": reason}))
                continue
            paper = data["papers"][positions[paper_id]]
            current = paper["reading_status"]
            if current != item["expected_status"]:
                normalized.append((None, {
                    "paper_id": paper_id, "title": paper["title"],
                    "action": "review", "reason": "预期状态不符",
                    "expected_status": item["expected_status"],
                    "current_status": current, "requested_status": item["status"],
                }))
                continue
            result = {"paper_id": paper_id, "title": paper["title"],
                      "previous_status": current, "status": item["status"],
                      "rule": item["rule"]}
            if current == item["status"]:
                normalized.append((None, {**result, "action": "skip"}))
                continue
            paper["reading_status"] = item["status"]
            normalized.append((paper_id, {**result, "action": "add"}))
        results = [result for _, result in normalized]
        return self.save_plan(data, results), results

    def link_note(self, paper_id, path, kind=None):
        self.get_paper(paper_id)
        path = path.replace("\\", "/")
        info = fingerprint(self.storage.path(path))
        data = copy.deepcopy(self.data)
        for note in data["notes"]:
            if note["path"].casefold() == path.casefold():
                if paper_id not in note["paper_ids"]:
                    note["paper_ids"].append(paper_id)
                if kind:
                    note["kind"] = kind
                break
        else:
            data["notes"].append({"path": path, "kind": kind or "reading",
                                  "paper_ids": [paper_id]})
        return self.apply(self.save_plan(
            data, [{"action": "link-note", "id": paper_id, "path": path}],
            {path: info}))

    def build(self):
        from .render import build_page
        with self.storage.lock():
            self.reload()
            return build_page(self.storage, self.require_data())

    def _check_base(self, plan):
        if (base_hash(read_catalog(self.storage)) != plan["base_sha256"]
                or self.storage.conflicts()):
            raise ValueError("目录已变化或出现冲突副本，请重新盘点")
        inplace = plan.get("inplace_hashes", {})
        for name, info in plan["sources"].items():
            if name in inplace:
                try:
                    current = fingerprint(self.storage.path(name))
                except FileNotFoundError as exc:
                    raise ValueError(
                        f"原地导入源文件已不存在，请重新预览 {name}") from exc
            else:
                current = fingerprint(self.storage.path(name))
            if current != info:
                raise ValueError(f"源文件指纹变化 {name}")
        for name in inplace:
            path = self.storage.path(name)
            try:
                info = fingerprint(path)
            except FileNotFoundError as exc:
                raise ValueError(
                    f"原地导入源文件已不存在，请重新预览 {name}") from exc
            if info["state"] != "local":
                raise ValueError(f"原地导入源文件仅联机或不可读，请重新预览 {name}")
        if plan["migration"]:
            current = file_hash(self.storage.path("README.md"))
            if current != plan["migration"]["readme_sha256"]:
                raise ValueError("原 README 已变化，请重新迁移")
            paths = {item["path"] for item in scan(self.storage, None)["archive"]}
            expected = {p for p in plan["sources"] if p.lower().endswith(".pdf")}
            direct = {p for p in expected if is_direct_pdf_path(p)}
            if paths != direct:
                raise ValueError("已归档文件列表发生变化")
        for item in plan["copies"]:
            verify_copy(self.storage.path(item["source"]), item["sha256"])

    def _verify_inplace_content(self, plan):
        """Read planned new files once, immediately before the final commit."""
        for name, expected in plan.get("inplace_hashes", {}).items():
            path = self.storage.path(name)
            try:
                info = fingerprint(path)
            except FileNotFoundError as exc:
                raise ValueError(
                    f"原地导入源文件已不存在，请重新预览 {name}") from exc
            if info["state"] != "local":
                raise ValueError(f"原地导入源文件仅联机或不可读，请重新预览 {name}")
            try:
                actual = file_hash(path)
                after = fingerprint(path)
            except FileNotFoundError as exc:
                raise ValueError(
                    f"原地导入源文件已不存在，请重新预览 {name}") from exc
            if after != info or actual != expected:
                raise ValueError(f"原地导入源文件内容已变化，请重新预览 {name}")

    def _check_planned_directories(self, plan):
        for name in plan.get("directories", []):
            if (not isinstance(name, str) or "/" in name or "\\" in name
                    or reserved_root_name(name)):
                raise ValueError(
                    f"目录名是保留名或非法分类目录，不能创建：{name!r}")
            target = self.storage.path(name)
            if target.is_symlink():
                raise ValueError(f"待创建的目录是链接 {name}")
            if os.path.lexists(target) and not target.is_dir():
                raise ValueError(f"目标目录已被文件占用 {name}")

    def _preflight(self, plan, resume):
        self._check_base(plan)
        self._ensure_page_replaceable()
        required = len(encode(plan["catalog"]))
        self._check_planned_directories(plan)
        for item in plan["copies"]:
            target = self.storage.path(item["target"])
            if not target.parent.is_dir():
                raise ValueError(f"目标分类不可用 {target.parent}")
            occupied = [p for p in target.parent.iterdir()
                        if p.name.casefold() == target.name.casefold()]
            if occupied:
                if not resume or len(occupied) != 1 or occupied[0].name != target.name:
                    raise ValueError(f"目标已被占用 {target}")
                verify_copy(target, item["sha256"])
            else:
                required += plan["sources"][item["source"]]["size"]
        if shutil.disk_usage(self.storage.root).free < required:
            raise ValueError("库所在磁盘空间不足")

    def _commit(self, plan):
        self._check_planned_directories(plan)
        self._check_base(plan)
        self._ensure_page_replaceable()
        self._verify_inplace_content(plan)
        for item in plan["copies"]:
            target = self.storage.path(item["target"])
            if not target.exists():
                with self.storage.open_file(item["source"]) as source:
                    with target.open("xb") as output:
                        shutil.copyfileobj(source, output)
            verify_copy(target, item["sha256"])
        for name in plan.get("directories", []):
            target = self.storage.path(name)
            if not target.exists():
                target.mkdir()
        self._check_base(plan)
        self._ensure_page_replaceable()
        self.storage.write_json(CATALOG, plan["catalog"])

    def _finish(self, plan, task):
        """Run only after catalog commit. Each step is safe to repeat."""
        from .render import build_page
        if task["move"]:
            for item in plan["copies"]:
                source = self.storage.path(item["source"])
                if source.exists():
                    if fingerprint(source) != plan["sources"][item["source"]]:
                        raise ValueError(f"收件箱文件变化，保留双方 {source}")
                    verify_copy(source, item["sha256"])
                    verify_copy(self.storage.path(item["target"]), item["sha256"])
                    source.unlink()
        if task["replace_readme"]:
            readme = self.storage.path("README.md")
            archive = self.storage.path("README.legacy.md")
            expected = plan["migration"]["readme_sha256"]
            rules = (DATA / "templates/library-readme.md").read_bytes()
            if not archive.exists():
                verify_copy(readme, expected)
                with archive.open("xb") as out:
                    out.write(readme.read_bytes())
            verify_copy(archive, expected)
            if readme.read_bytes() != rules:
                verify_copy(readme, expected)
                atomic_write(readme, rules)
        elif plan.get("setup") or plan["results"] == [{"action": "init"}]:
            readme = self.storage.path("README.md")
            if not readme.exists():
                rules = (DATA / "templates/library-readme.md").read_bytes()
                with readme.open("xb") as stream:
                    stream.write(rules)
        result = {"revision": self.data["revision"], "results": plan["results"]}
        result.update(plan_diagnostics(plan))
        try:
            build_page(self.storage, self.data)
        except (OSError, ValueError, ImportError) as exc:
            result["warning"] = f"目录已提交，页面未更新。请执行 build。{exc}"
        return result

    def _retire_stale_inplace_pending(self, pending, plan, key, reason):
        """Retire only an uncommitted in-place plan with no filesystem effects."""
        if self.raw == encode(plan["catalog"]):
            return None
        if plan.get("copies") or not plan.get("inplace_hashes"):
            return None
        if pending.get("move") or pending.get("replace_readme"):
            return None
        for name in plan.get("directories", []):
            try:
                if os.path.lexists(self.storage.path(name)):
                    return None
            except (OSError, ValueError):
                return None
        record = {**pending, "state": "invalidated", "reason": str(reason)}
        path = self.storage.work / f"{key}.invalidated.json"
        try:
            atomic_write(path, encode(record))
            self.pending.unlink()
        except OSError:
            return None
        return path

    def _invalidated_error(self, error, diagnostics):
        return ValueError(
            f"{error}；未完成提交尚未创建目录或文件，已安全作废并保留诊断 "
            f"{diagnostics}。请重新检查文件后运行原预览命令。")

    def apply(self, path=None, *, move=False, replace_readme=False):
        """Apply a local plan or resume the interrupted transaction."""
        with self.storage.lock():
            self.reload()
            pending = None
            if self.pending.exists():
                pending = json.loads(self.pending.read_bytes())
            if path is None:
                if not pending:
                    return {"state": "idle"}
                path = pending["plan"]
            path = Path(path).resolve(strict=True)
            raw = path.read_bytes()
            key = digest(raw)
            if path != self.storage.work / "plans" / (key + ".json"):
                raise ValueError("只接受本库生成的未修改计划")
            plan = json.loads(raw)
            validate(self.storage, plan["catalog"])
            log = self.storage.work / (key + ".done.json")
            if log.exists():
                if pending and pending["plan"] == str(path):
                    self.pending.unlink()
                return {"state": "already_applied",
                        "revision": self.require_data()["revision"],
                        **plan_diagnostics(plan)}
            if pending and pending["plan"] != str(path):
                # A new preview is allowed only after proving the old in-place
                # plan is invalid and that its interrupted commit had no effects.
                try:
                    old_path = Path(pending["plan"]).resolve(strict=True)
                    old_raw = old_path.read_bytes()
                    old_key = digest(old_raw)
                    old_plan = json.loads(old_raw)
                    if old_path != self.storage.work / "plans" / (
                            old_key + ".json"):
                        raise ValueError("待处理计划路径无效")
                    validate(self.storage, old_plan["catalog"])
                    try:
                        self._check_base(old_plan)
                        self._verify_inplace_content(old_plan)
                    except ValueError as exc:
                        retired = self._retire_stale_inplace_pending(
                            pending, old_plan, old_key, exc)
                        if retired is not None:
                            pending = None
                except (OSError, KeyError, TypeError, ValueError):
                    pass
                if pending:
                    raise ValueError("上次提交未完成，请先执行 recover")
            if replace_readme and not plan["migration"]:
                raise ValueError("仅迁移计划可替换旧 README")
            task = pending or {"plan": str(path), "move": move,
                               "replace_readme": replace_readme}
            committed = pending and self.raw == encode(plan["catalog"])
            if not committed:
                if (plan["base_revision"] != (self.data or {}).get("revision", 0)
                        or base_hash(self.raw) != plan["base_sha256"]):
                    expired = ValueError("计划已过期，请重新盘点")
                    if pending:
                        retired = self._retire_stale_inplace_pending(
                            pending, plan, key, expired)
                        if retired is not None:
                            raise self._invalidated_error(expired, retired) from expired
                    raise expired
                if plan["catalog"] == self.data:
                    return {"state": "unchanged", "revision": self.data["revision"],
                            "results": plan["results"], **plan_diagnostics(plan)}
                try:
                    self._preflight(plan, bool(pending))
                except ValueError as exc:
                    if pending:
                        retired = self._retire_stale_inplace_pending(
                            pending, plan, key, exc)
                        if retired is not None:
                            raise self._invalidated_error(exc, retired) from exc
                    raise
                if not pending:
                    if replace_readme and self.storage.path("README.legacy.md").exists():
                        raise ValueError("README.legacy.md 已存在")
                    if self.raw is not None:
                        snapshot = self.storage.work / (key + ".before.json")
                        atomic_write(snapshot, self.raw)
                    atomic_write(self.pending, encode(task))
                    pending = task
                try:
                    self._commit(plan)
                except ValueError as exc:
                    retired = self._retire_stale_inplace_pending(
                        pending, plan, key, exc) if pending else None
                    if retired is not None:
                        raise self._invalidated_error(exc, retired) from exc
                    raise
                self.reload()
            if self.raw != encode(plan["catalog"]):
                raise ValueError("提交后目录发生变化，停止后续操作")
            result = self._finish(plan, task)
            atomic_write(log, encode({**task, **result}))
            self.pending.unlink()
            return result
