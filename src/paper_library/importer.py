"""Plan non-destructive, in-place registration of PDFs already in a library."""

import copy
import os
from pathlib import PurePosixPath
import re

from .inventory import discover, scan
from .migration import new_id
from .storage import (
    INBOX, file_hash, fingerprint, reserved_root_name, valid_part,
)
from .validation import validate


COLLECTION_KEY = re.compile(r"^(0[1-9]|[1-9][0-9])$")
CHOICE_COLLECTION_KEYS = {"key", "folder"}
CHOICE_PAPER_KEYS = {"source", "collection", "title", "tags", "evidence"}


class Review(ValueError):
    """One imported file needs a user decision without blocking others."""


class ImportPlanner:
    """Register unregistered PDFs where they are, preserving existing records."""

    def __init__(self, storage, data, choices=None, notices=None):
        self.storage = storage
        self.existed = data is not None
        self.data = copy.deepcopy(data) if data is not None else {
            "schema_version": 1, "revision": 0, "collections": {},
            "papers": [], "notes": [],
        }
        if not self.existed:
            self.data["collections"] = discover(storage)
        self.inventory = scan(storage, data, recursive=True)
        self.results = []
        self.sources = {}
        self.directories = []
        self.notices = list(notices or [])
        self.incomplete = list(self.inventory.get("incomplete", []))
        self.added_hashes = {}
        self._existing_hashes = {}
        self._new_hashes = {}
        self._existing_papers = list((data or {}).get("papers", []))
        self._existing_by_size = {}
        observed = {
            item["path"].casefold(): item
            for item in self.inventory["archive"]
            if item.get("registered") and "size" in item
        }
        for paper in self._existing_papers:
            for entry in paper["files"]:
                info = observed.get(entry["path"].casefold())
                if info is not None:
                    self._existing_by_size.setdefault(
                        info["size"], []).append((entry["path"], entry))
        self._overrides = {}
        self._choice_order = []
        self._choice_sources = {}
        self._read_choices({} if choices is None else choices)

    def _read_choices(self, choices):
        if not isinstance(choices, dict):
            raise ValueError("导入选择应为 JSON 对象")
        if choices.keys() - {"collections", "papers"}:
            raise ValueError("导入选择含未知字段")
        collections = choices.get("collections", [])
        papers = choices.get("papers", [])
        if not isinstance(collections, list) or not isinstance(papers, list):
            raise ValueError("collections 和 papers 应为数组")
        for item in collections:
            if not isinstance(item, dict) or set(item) != CHOICE_COLLECTION_KEYS:
                raise ValueError("每个分类选择需要且只接受 key、folder")
            key, folder = item["key"], item["folder"]
            if (not isinstance(key, str) or not COLLECTION_KEY.fullmatch(key)
                    or not isinstance(folder, str) or "/" in folder
                    or not valid_part(folder) or folder.casefold()
                    == INBOX.casefold()):
                raise ValueError(f"分类键或目录名无效 {item!r}")
            existing = self.data["collections"].get(key)
            if existing is not None and existing != folder:
                raise ValueError(f"分类编号已有不同目录 {key}")
            if any(other != key and value.casefold() == folder.casefold()
                   for other, value in self.data["collections"].items()):
                raise ValueError(f"分类目录已对应其他编号 {folder}")
            path = self.storage.path(folder)
            if reserved_root_name(folder):
                raise ValueError(f"分类目录名是保留名 {folder}")
            if path.is_symlink():
                raise ValueError(f"分类目录不能是链接 {folder}")
            if os.path.lexists(path) and not path.is_dir():
                raise ValueError(f"分类目录与已有文件冲突 {folder}")
            if existing is None:
                self.data["collections"][key] = folder
                if not path.is_dir():
                    self.directories.append(folder)
        seen = set()
        for item in papers:
            if not isinstance(item, dict) or "source" not in item:
                raise ValueError("每条论文选择需要 source")
            if item.keys() - CHOICE_PAPER_KEYS:
                raise ValueError(f"论文选择含未知字段 {item.get('source')!r}")
            source = item["source"]
            if not isinstance(source, str) or not source.strip():
                raise ValueError("论文选择 source 应为非空相对路径")
            source = source.replace("\\", "/").removeprefix("./")
            self.storage.path(source)
            if not source.lower().endswith(".pdf"):
                raise ValueError(f"论文选择不是 PDF {source}")
            key = source.casefold()
            if key in seen:
                raise ValueError(f"论文选择重复 {source}")
            seen.add(key)
            override = {name: value for name, value in item.items()
                        if name not in {"source", "evidence"}}
            evidence = item.get("evidence", "")
            if override and (not isinstance(evidence, str)
                             or not evidence.strip()):
                raise ValueError(f"覆盖题名、标签或分类需要 evidence {source}")
            if "collection" in override:
                value = override["collection"]
                if not isinstance(value, str) or value not in self.data["collections"]:
                    raise ValueError(f"未知分类 {value!r} {source}")
            if "title" in override:
                value = override["title"]
                if not isinstance(value, str) or not value.strip():
                    raise ValueError(f"题名应为非空文本 {source}")
                override["title"] = value.strip()
            if "tags" in override:
                value = override["tags"]
                if (not isinstance(value, list) or any(
                        not isinstance(tag, str) or not tag.strip()
                        for tag in value) or len(set(value)) != len(value)):
                    raise ValueError(f"标签应为不重复的非空文本数组 {source}")
            override["evidence"] = evidence.strip() if isinstance(evidence, str) else ""
            self._overrides[key] = override
            self._choice_order.append(key)
            self._choice_sources[key] = source

    def _add_unclassified(self):
        for number in range(1, 100):
            key = f"{number:02d}"
            if key in self.data["collections"]:
                continue
            folder = f"{key}_未分类"
            if any(value.casefold() == folder.casefold()
                   for value in self.data["collections"].values()):
                continue
            path = self.storage.path(folder)
            if reserved_root_name(folder):
                continue
            if path.is_symlink():
                continue
            if os.path.lexists(path) and not path.is_dir():
                continue
            self.data["collections"][key] = folder
            if not path.is_dir():
                self.directories.append(folder)
            return key
        raise ValueError("没有可用的分类编号，请先整理已有分类")

    def _fallback_collection(self, source):
        collections = self.data["collections"]
        top = source.split("/", 1)[0] if "/" in source else ""
        if top:
            for key, folder in collections.items():
                if folder.casefold() == top.casefold():
                    return key
        for key, folder in collections.items():
            lowered = folder.casefold()
            if lowered == "未分类" or lowered.endswith("_未分类"):
                return key
        return self._add_unclassified()

    def _existing_hash(self, entry, info):
        """Return a reliable existing hash or raise when it cannot be checked."""
        known = entry.get("sha256")
        if info["state"] == "online_only":
            if known is None:
                raise Review("同大小候选仅联机且无已登记摘要，无法核对重复")
            return known
        path = entry["path"]
        cached = self._existing_hashes.get(path)
        if cached is not None and cached[0] == info:
            return cached[1]
        try:
            value = file_hash(self.storage.path(path))
            after = fingerprint(self.storage.path(path))
        except OSError as exc:
            raise Review(f"无法读取已有文件核对重复 {path}: {exc}") from exc
        if after != info:
            raise Review(f"核对重复时已有文件发生变化 {path}")
        if known is not None and known != value:
            raise Review(f"已登记文件内容与目录摘要不符 {path}")
        self._existing_hashes[path] = (info, value)
        return value

    def _duplicate(self, info, sha):
        for path, entry in self._existing_by_size.get(info["size"], ()):
            try:
                other = fingerprint(self.storage.path(path))
            except FileNotFoundError:
                continue
            except OSError as exc:
                raise Review(f"无法查看已有文件核对重复 {path}: {exc}") from exc
            if other.get("size") != info["size"]:
                continue
            if self._existing_hash(entry, other) == sha:
                return path
        return None

    def _add_file(self, item):
        source = item["path"]
        key = source.casefold()
        override = self._overrides.get(key, {})
        if item["state"] == "online_only":
            raise Review("仅联机文件，未读取正文；可设为本地可用后重试")
        if item["state"] != "local":
            raise Review(f"无法读取源文件 {item.get('error', item['state'])}")
        path = self.storage.path(source)
        before = fingerprint(path)
        if before["state"] != "local":
            raise Review("源文件仅联机")
        sha = file_hash(path)
        if before != fingerprint(path):
            raise Review("计算摘要时源文件发生变化")
        existing = self._duplicate(before, sha)
        if existing is not None:
            return {"source": source, "action": "skip", "existing": existing,
                    "reason": "已有相同内容，未重复登记"}
        if sha in self._new_hashes:
            return {"source": source, "action": "skip",
                    "existing": self._new_hashes[sha],
                    "reason": "本批已有相同内容，未重复登记"}
        collection = override.get("collection") or self._fallback_collection(source)
        title = override.get("title") or PurePosixPath(source).stem.strip()
        if not title:
            raise Review("无法从文件名得到非空标题")
        tags = list(override.get("tags", []))
        paper_id = new_id(self.data["papers"])
        paper = {
            "id": paper_id, "title": title, "collection": collection,
            "tags": tags, "reading_status": "unknown",
            "files": [{"path": source, "language": "unknown",
                        "role": "unknown", "sha256": sha}],
        }
        self.data["papers"].append(paper)
        self._new_hashes[sha] = source
        self.sources[source] = before
        self.added_hashes[source] = sha
        result = {"source": source, "action": "add", "id": paper_id,
                  "collection": collection, "title": title,
                  "title_provisional": "title" not in override}
        if override.get("evidence"):
            result["evidence"] = override["evidence"]
        return result

    def run(self):
        unregistered = [item for item in self.inventory["archive"]
                        if not item.get("registered")
                        and item["state"] != "missing"]
        found = {item["path"].casefold() for item in unregistered}
        for item in unregistered:
            source = item["path"]
            try:
                result = self._add_file(item)
            except (OSError, ValueError, TypeError) as exc:
                result = {"source": source, "action": "review",
                          "reason": str(exc)}
            self.results.append(result)
        for key in self._choice_order:
            if key in found:
                continue
            registered = any(
                entry["path"].casefold() == key
                for paper in self._existing_papers for entry in paper["files"])
            self.results.append({
                "source": self._choice_sources[key],
                "action": "review",
                "reason": ("文件已登记，原地导入不改动已有字段" if registered
                           else "选择文件中的路径不在可导入清单"),
            })
        if not self.data["collections"]:
            self._add_unclassified()
        if not self.existed:
            inbox = self.storage.path(INBOX)
            if inbox.is_symlink() or (os.path.lexists(inbox)
                                     and not inbox.is_dir()):
                raise ValueError(f"{INBOX} 不是可用的目录")
            if not inbox.is_dir():
                self.directories.append(INBOX)
        self.directories = list(dict.fromkeys(self.directories))
        validate(self.storage, self.data)
        return self.data, self.results, self.sources, self.directories
