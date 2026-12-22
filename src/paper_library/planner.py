"""Resolve inbox proposals into conservative, reviewable changes."""

import copy
from difflib import SequenceMatcher
import json
from pathlib import PurePosixPath
import re
import secrets

from .migration import new_id, norm
from .storage import INBOX, atomic_write, encode, file_hash, fingerprint, valid_part
from .validation import SCHEMA, validate, validate_shape


class Review(ValueError):
    """One proposal needs human review. Other proposals may proceed."""


def normalize(field, value):
    if field == "doi":
        return re.sub(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", "",
                      value.strip(), flags=re.I).lower()
    value = re.sub(r"^(?:https?://arxiv\.org/(?:abs|pdf)/|arxiv:\s*)", "",
                   value.strip(), flags=re.I)
    return re.sub(r"v\d+$", "", value.removesuffix(".pdf"), flags=re.I).lower()


def candidate_keys(text):
    """Remove filename-only hints for candidate search, never for identity."""
    return norm(re.sub(r"(_zh)?(_[A-Za-z]+\d{4})?$", "", text, flags=re.I))


def match_paper(papers, meta, explicit, filename):
    """Resolve identifiers before considering weak title candidates."""
    matches = {}
    for field in ("doi", "arxiv"):
        if field in meta:
            meta[field] = normalize(field, meta[field])
            for paper in papers:
                if field in paper and normalize(field, paper[field]) == meta[field]:
                    matches.setdefault(paper["id"], {})[field] = meta[field]
    if len(matches) > 1 or (explicit and matches and explicit not in matches):
        raise Review(f"标识冲突 {matches} 指定 ID {explicit}")
    choice = explicit or next(iter(matches), None)
    if choice:
        paper = next((p for p in papers if p["id"] == choice), None)
        if not paper:
            raise Review(f"指定 ID 不存在 {choice}")
        for key in ("doi", "arxiv"):
            if key in paper and key in meta and normalize(key, paper[key]) != meta[key]:
                raise Review(f"{choice} 的 {key} 冲突 {paper[key]} / {meta[key]}")
        if meta.get("collection", paper["collection"]) != paper["collection"]:
            raise Review(f"与 {choice} 归档目录不同")
        return paper

    title = norm(meta.get("title", ""))
    if not title:
        raise Review("新论文缺少标题")
    candidates = []
    for paper in papers:
        names = [paper["title"], *paper.get("aliases", [])]
        names.extend(PurePosixPath(f["path"]).stem for f in paper["files"])
        similar = any(
            SequenceMatcher(None, candidate_keys(value),
                            candidate_keys(name)).ratio() >= 0.92
            for value in [meta["title"], filename] for name in names)
        if similar:
            candidates.append(paper["id"])
    if candidates:
        raise Review(f"仅标题相似，需核实 {candidates}")
    return None


def target_name(paper, entry, occupied):
    """Never choose an existing destination, including case-only conflicts."""
    suffix = "_zh" if entry["language"] == "zh" else ""
    pub = paper.get("publication")
    if pub and pub["kind"] in ("conference", "journal", "workshop"):
        suffix += "_" + pub["venue"] + str(pub["year"])
    base = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", paper["title"] + suffix)
    base = base.strip(" .")[:180]
    if not valid_part(base + ".pdf"):
        raise Review("无法生成合法文件名")
    name = base + ".pdf"
    if name.casefold() in occupied:
        tag = paper["id"][-6:]
        name = f"{base}_{tag}.pdf"
        while name.casefold() in occupied:
            name = f"{base}_{secrets.token_hex(3)}.pdf"
    return name


class Planner:
    """Build a prospective catalog, tracking every source that affected it."""

    def __init__(self, storage, data):
        self.storage = storage
        self.data = copy.deepcopy(data)
        self.copies = []
        self.sources = {}
        self.results = []
        self.cache_file = storage.work / "digests.json"
        self.cache = {}
        if self.cache_file.is_file():
            self.cache = json.loads(self.cache_file.read_bytes())
        self.existing = [f for p in data["papers"] for f in p["files"]]

    def compare(self, info, sha):
        """Hash only size candidates. Never hydrate an online-only file."""
        pending = []
        for item in self.copies:
            if sha == item["sha256"]:
                return item["target"]
        for entry in self.existing:
            name = entry["path"]
            path = self.storage.path(name)
            try:
                other = fingerprint(path)
            except OSError:
                pending.append(name)
                continue
            if info["size"] != other["size"]:
                continue
            cached = self.cache.get(name, {})
            previous = cached.get("fingerprint", {})
            if all(previous.get(k) == other[k] for k in ("size", "mtime_ns")):
                value = cached["sha256"]
            elif other["state"] == "online_only":
                pending.append(name)
                continue
            else:
                value = file_hash(path)
                if fingerprint(path) != other:
                    raise Review(f"比对过程中发生变更 {name}")
                self.cache[name] = {"fingerprint": other, "sha256": value}
            if entry.get("sha256", value) != value:
                pending.append(name)
            elif sha == value:
                return name
            self.sources[name] = other
        if pending:
            raise Review(f"候选缺失、仅联机或内容变化 {pending}")
        return None

    def propose(self, proposal):
        if not isinstance(proposal, dict):
            raise Review("提议应为对象")
        source = proposal.get("source")
        if not isinstance(source, str) or source.split("/")[:-1] != [INBOX] or (
                not source.lower().endswith(".pdf")):
            raise Review("只接受收件箱直属 PDF")
        if proposal.keys() - {"source", "paper", "file", "paper_id", "evidence"}:
            raise Review("提议含未知字段")
        evidence = proposal.get("evidence", "")
        if not isinstance(evidence, str) or not evidence.strip():
            raise Review("请说明分类或合并依据")
        path = self.storage.path(source)
        info = fingerprint(path)
        if info["state"] != "local":
            raise Review("源文件仅联机")
        sha = file_hash(path)
        if info != fingerprint(path):
            raise Review("计算摘要时源文件发生变更")
        duplicate = self.compare(info, sha)
        if duplicate:
            return {"action": "skip", "existing": duplicate}
        trial = copy.deepcopy(self.data)
        meta = dict(proposal.get("paper", {}))
        if meta.keys() & {"id", "files", "reading_status"}:
            raise Review("不能通过入库提议指定 ID、文件列表或阅读状态")
        entry = {"language": "unknown", "role": "unknown", **proposal.get("file", {})}
        if entry.keys() - {"language", "role", "version"}:
            raise Review("文件属性只接受 language、role、version")
        if "publication" in meta:
            validate_shape(meta["publication"], SCHEMA["definitions"]["publication"])
        version = re.search(r"v\d+(?=(?:\.pdf)?$)", meta.get("arxiv", ""), re.I)
        if version:
            entry.setdefault("version", version[0])
        paper = match_paper(trial["papers"], meta, proposal.get("paper_id"),
                            path.stem)
        if paper:
            action = "append"
            for key, value in meta.items():
                paper.setdefault(key, value)
            paper["tags"] = list(dict.fromkeys(paper["tags"] + meta.get("tags", [])))
        else:
            action = "add"
            paper = {"id": new_id(trial["papers"]), "tags": [], **meta,
                     "reading_status": "unread", "files": []}
            trial["papers"].append(paper)
        folder = trial["collections"].get(paper.get("collection"))
        if not folder:
            raise Review("请选择已有分类编号")
        occupied = {p.name.casefold() for p in self.storage.list_files(folder)}
        occupied.update(PurePosixPath(f["path"]).name.casefold()
                        for p in trial["papers"] if p["collection"] == paper["collection"]
                        for f in p["files"])
        target = folder + "/" + target_name(paper, entry, occupied)
        paper["files"].append({**entry, "sha256": sha, "path": target})
        validate(self.storage, trial)
        self.data = trial
        self.sources[source] = info
        self.copies.append({"source": source, "target": target, "sha256": sha})
        return {"action": action, "id": paper["id"], "target": target,
                "evidence": evidence}

    def run(self, proposals):
        if not isinstance(proposals, list):
            raise ValueError("提议文件应为 JSON 数组")
        for proposal in proposals:
            try:
                result = self.propose(proposal)
            except (OSError, ValueError, TypeError, AttributeError) as exc:
                result = {"action": "review", "reason": str(exc)}
            source = proposal.get("source") if isinstance(proposal, dict) else None
            self.results.append({"source": source, **result})
        if self.cache:
            self.storage.work.mkdir(parents=True, exist_ok=True)
            atomic_write(self.cache_file, encode(self.cache))
