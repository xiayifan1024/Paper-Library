"""Read the legacy Markdown catalog without opening any PDF."""

import json
from pathlib import PurePosixPath
import re
import secrets
from urllib.parse import unquote

from . import DATA
from .inventory import discover, inspect_path, scan
from .storage import digest
from .validation import validate


LINK = re.compile(r"\[([^]]+)\]\(<?([^>]+?\.pdf)>?\)", re.I)
SUFFIX = re.compile(r"_(?:[A-Za-z]+\d{4})(?:-Workshop-[\w-]+)?(?:_\d+)?$")
EVIDENCE = re.compile(r"^\|\s*([^|]+?)\s*\|\s*([A-Za-z]+)(\d{4})"
                      r"(-Workshop-[^| ]+)?\s*\|\s*(.+?)\s*\|\s*$")


def new_id(papers):
    while True:
        value = "p_" + secrets.token_hex(6)
        if all(item["id"] != value for item in papers):
            return value


def clean_title(text):
    return SUFFIX.sub("", text).removesuffix("_zh").removesuffix("（中文版本）")


def norm(text):
    return re.sub(r"[\W_]", "", text.casefold())


def add_publications(lines, papers, report):
    """Associate evidence only with a unique matching title, never by venue."""
    for line in lines:
        row = EVIDENCE.match(line)
        if not row:
            continue
        label, venue, year, workshop, source = row.groups()
        key = norm(clean_title(label.removesuffix("（英文及中文）")))
        matches = [p for p in papers if norm(p["title"]).startswith(key)]
        if len(matches) != 1:
            report["unmatched_evidence"].append(label)
            continue
        paper = matches[0]
        kind = "journal" if venue in ("TACO", "AIR") else "conference"
        if workshop:
            kind = "workshop"
            venue += workshop
        pub = {"kind": kind, "venue": venue, "year": int(year),
               "evidence": source}
        if "publication" in paper and paper["publication"] != pub:
            report["issues"].append(f"出处冲突 {label}")
            continue
        paper["publication"] = pub
        if match := re.search(r"DOI[:：]\s*(10\.\d+/[\w./-]+)", source, re.I):
            paper["doi"] = match[1].rstrip(".").lower()
        for name, url in re.findall(r"\[([^]]+)\]\((https?://[^\s)]+)\)", source):
            paper.setdefault("links", {})[name] = url


def parse_papers(lines, folders, report):
    """Group only explicit paired links or an explicit version description."""
    hints = json.loads((DATA / "templates/legacy-hints.json").read_bytes())
    by_title = {}
    papers = []
    for line in lines:
        if not line.startswith("- ["):
            continue
        links = LINK.findall(line)
        if not links:
            continue
        summary = line.partition(" — ")[2].strip()
        label, path = links[0]
        folder = unquote(path).removeprefix("./").split("/")[0]
        if folder not in folders:
            report["issues"].append(f"分类未找到 {path}")
            continue
        title = clean_title(label)
        key = (folder, norm(title))
        previous = by_title.get(key)
        paired = "中文版本" in label + summary or "同一论文的另一份" in summary
        if previous and paired:
            paper = previous
            report["groups"].append({"title": title, "evidence": summary or label})
        else:
            if previous:
                report["issues"].append(f"同名条目需核对 {title}")
            paper = {"id": new_id(papers), "title": title,
                     "collection": folders[folder], "tags": [],
                     "reading_status": "unknown", "files": []}
            if summary:
                paper["summary_zh"] = summary
            if ":" in title:
                paper["aliases"] = [title.split(":", 1)[0]]
            if title in hints:
                paper["aliases"] = hints[title]["aliases"]
                paper["tags"] = hints[title]["tags"]
            by_title[key] = paper
            papers.append(paper)
        if len(links) > 1:
            report["groups"].append({"title": title, "evidence": line})
            if any("中文版本" not in name for name, _ in links[1:]):
                report["issues"].append(f"同一行有未说明关系的链接 {title}")
        for name, url in links:
            path = unquote(url).removeprefix("./")
            zh = "中文版本" in name or re.search(r"_zh[_.]", path)
            role = "original"
            if zh:
                role = "translation" if "中文版本" in name + summary else "unknown"
            paper["files"].append({"path": path, "language": "zh" if zh else "en",
                                   "role": role})
    return papers


def is_direct_pdf_path(path):
    """Whether a legacy list path is directly inside its collection folder."""
    return len(path.split("/")) == 2


def legacy_readme_status(storage):
    """Classify README ownership without changing its bytes or encoding."""
    try:
        raw = storage.path("README.md").read_bytes()
    except FileNotFoundError:
        return "missing", "未找到 README.md"
    except OSError as exc:
        return "unreadable", f"无法读取 README.md：{exc}"
    try:
        lines = raw.decode("utf-8-sig").splitlines()
    except UnicodeDecodeError as exc:
        return "unreadable", f"README.md 不是 UTF-8，无法判定旧清单：{exc}"
    folders = set(discover(storage).values())
    if not folders:
        return "ordinary", "未发现顶层编号分类，README.md 不按旧清单处理"
    for line in lines:
        if not line.startswith("- ["):
            continue
        for _, url in LINK.findall(line):
            relative = unquote(url).removeprefix("./")
            parts = relative.split("/")
            if is_direct_pdf_path(relative) and parts[0] in folders:
                return "legacy", "README.md 清单与顶层编号分类对应"
    return "ordinary", "README.md 没有指向已发现编号分类的 PDF 清单"


def has_legacy_listing(storage):
    """Recognize the old Markdown PDF list before choosing an import route."""
    return legacy_readme_status(storage)[0] == "legacy"


def migrate(storage):
    """Return a candidate and a reconciliation report. Leave the root intact."""
    inventory = scan(storage, None)
    readme = storage.path("README.md").read_bytes()
    lines = readme.decode("utf-8-sig").splitlines()
    report = {"inbox": inventory["inbox"], "issues": inventory["issues"],
              "groups": [], "unmatched_evidence": [], "unlinked_notes": [],
              "readme_sha256": digest(readme)}
    folders = inventory["collections"]
    papers = parse_papers(lines, {v: k for k, v in folders.items()}, report)
    add_publications(lines, papers, report)
    notes = []
    for note in inventory["notes"]:
        path = note["path"]
        folder = PurePosixPath(path).parent.name
        matches = [p["id"] for p in papers if folder in p.get("aliases", [])
                   or folder == p["title"]]
        if len(matches) == 1:
            kind = "experiment" if "实验" in PurePosixPath(path).name else "reading"
            notes.append({"path": path, "kind": kind, "paper_ids": matches})
        else:
            report["unlinked_notes"].append(path)
    data = {"schema_version": 1, "revision": 1, "collections": folders,
            "papers": papers, "notes": notes}
    validate(storage, data)
    paths = {f["path"] for p in papers for f in p["files"]}
    archive = {item["path"] for item in inventory["archive"]}
    direct = {path for path in paths if is_direct_pdf_path(path)}
    missing = set(direct - archive)
    unlisted = archive - direct
    for path in sorted(paths - direct):
        info = inspect_path(storage, path)
        if info["state"] == "missing":
            missing.add(path)
        elif info["state"] not in ("local", "online_only"):
            report["issues"].append(
                f"嵌套引用无法核实 {path}: {info.get('error', info['state'])}")
    report.update(missing=sorted(missing), unlisted=sorted(unlisted),
                  papers=len(papers), files=len(paths), notes=len(notes),
                  publications=sum("publication" in p for p in papers))
    if not paths or report["missing"] or report["unlisted"]:
        report["issues"].append("旧目录与磁盘未对齐，请检查 missing 和 unlisted")
    return data, report
