"""Metadata-only inventory. Deep verification is always explicit."""

import os
import re
import stat

from .storage import INBOX, file_hash, fingerprint


SKIPPED_DIRECTORIES = frozenset({
    "assets", "__pycache__", "node_modules", "build", "dist", "venv",
    "site-packages",
})
SCAN_RETRY = "检查该路径的读取权限或同步状态，恢复后重新运行 scan --recursive 或 plan-import。"


def record_incomplete(report, path, error):
    """Record a completeness failure without treating a skipped cache as one."""
    reason = str(error) or "无法读取"
    incomplete = report.setdefault("incomplete", [])
    if any(item["path"] == path and item["reason"] == reason
           for item in incomplete):
        return
    incomplete.append({"path": path, "reason": reason, "retry": SCAN_RETRY})
    report["issues"].append(f"{path}: {reason}")


def discover(storage):
    """Use numbered directories only before a catalog exists."""
    folders = {}
    for path in storage.list_files():
        if re.match(r"^(0[1-9]|[1-9]\d)_", path.name) and path.is_dir():
            key = path.name[:2]
            if key in folders:
                raise ValueError(f"重复分类编号 {key}")
            folders[key] = path.name
    return folders


def _is_link(path):
    """Recognize symbolic links and Windows junctions without following them."""
    try:
        if path.is_symlink():
            return True
        is_junction = getattr(os.path, "isjunction", None)
        if is_junction is not None:
            return is_junction(path)
        # Python 3.11 on Windows exposes the junction tag through lstat.
        if os.name != "nt":
            return False
        tag = getattr(path.lstat(), "st_reparse_tag", 0)
        return tag == stat.IO_REPARSE_TAG_MOUNT_POINT
    except OSError:
        return True


def _is_tool_directory(path):
    """Detect a nested Paper Library checkout without reading user PDFs."""
    if not ((path / "papers.py").is_file()
            and (path / "src" / "paper_library").is_dir()):
        return False
    project = path / "pyproject.toml"
    try:
        return "paper-library-local" in project.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return False


def walk_files(storage, report):
    """Yield non-linked files deterministically, skipping caches and links.

    Links are never followed, including directory junctions, so an in-root
    path cannot become a cycle or unexpectedly reach outside the library.
    """
    stack = [("", storage.root)]
    visited = set()
    while stack:
        relative, base = stack.pop()
        try:
            resolved = base.resolve()
        except OSError as exc:
            record_incomplete(report, relative or ".", exc)
            continue
        if resolved in visited:
            report["skipped"].append({
                "path": relative or ".", "reason": "目录已访问，跳过循环"})
            continue
        visited.add(resolved)
        try:
            entries = storage.list_files(relative or None)
        except (OSError, ValueError) as exc:
            record_incomplete(report, relative or ".", exc)
            continue
        directories = []
        for entry in entries:
            name = entry.name
            child = f"{relative}/{name}" if relative else name
            if name.startswith("."):
                continue
            if _is_link(entry):
                report["skipped"].append({
                    "path": child, "reason": "链接不跟随"})
                continue
            try:
                is_directory = entry.is_dir()
            except OSError as exc:
                record_incomplete(report, child, exc)
                continue
            if is_directory:
                lowered = name.casefold()
                if (lowered in SKIPPED_DIRECTORIES
                        or lowered.endswith(".egg-info")
                        or _is_tool_directory(entry)):
                    continue
                directories.append((child, entry))
            else:
                yield child, entry
        for item in reversed(directories):
            stack.append(item)


def inspect_path(storage, relative):
    try:
        return {"path": relative, **fingerprint(storage.path(relative))}
    except FileNotFoundError:
        return {"path": relative, "state": "missing"}
    except (OSError, ValueError) as exc:
        return {"path": relative, "state": "unverified", "error": str(exc)}


def scan(storage, data, recursive=False):
    """List PDFs and notes without reading PDF content.

    The default remains the lightweight inbox/direct-archive view, plus
    registered files at any safe path so they are never reported as missing.
    With recursive=True, unregistered PDFs below the root are also listed.
    """
    folders = data["collections"] if data is not None else discover(storage)
    registered = {f["path"].casefold() for p in (data or {}).get("papers", [])
                  for f in p["files"]}
    report = {"issues": storage.conflicts(), "skipped": [], "incomplete": []}
    result = {"collections": folders, "inbox": [], "archive": [], "notes": [],
              "issues": report["issues"], "skipped": report["skipped"],
              "incomplete": report["incomplete"]}
    seen = set()

    def add_pdf(relative, bucket, is_registered):
        key = relative.casefold()
        if key in seen:
            return
        info = inspect_path(storage, relative)
        if info["state"] == "missing":
            return
        seen.add(key)
        info["registered"] = is_registered
        if info["state"] == "unverified":
            record_incomplete(report, relative,
                              info.get("error", "无法读取文件元数据"))
        result[bucket].append(info)

    # Registered files may live outside collection folders after an in-place
    # import. Include them in both modes so missing never means "not direct".
    for paper in (data or {}).get("papers", []):
        for entry in paper["files"]:
            relative = entry["path"]
            bucket = ("inbox" if relative.split("/", 1)[0].casefold()
                      == INBOX.casefold() else "archive")
            add_pdf(relative, bucket, True)

    for folder in [INBOX, *folders.values()]:
        try:
            for path in storage.list_files(folder):
                if path.suffix.lower() != ".pdf":
                    continue
                relative = f"{folder}/{path.name}"
                key = relative.casefold()
                bucket = "inbox" if folder == INBOX else "archive"
                add_pdf(relative, bucket, key in registered)
        except FileNotFoundError as exc:
            if data is not None:
                record_incomplete(report, folder, exc)
        except (OSError, ValueError) as exc:
            record_incomplete(report, folder, exc)
    walked = list(walk_files(storage, report))
    if recursive:
        for relative, path in walked:
            if path.suffix.lower() != ".pdf":
                continue
            top = relative.split("/", 1)[0].casefold()
            if top == INBOX.casefold():
                continue
            add_pdf(relative, "archive", relative.casefold() in registered)
    for relative, path in walked:
        if (path.suffix.lower() == ".md" and relative.lower()
                not in {"readme.md", "readme.legacy.md"}):
            result["notes"].append(inspect_path(storage, relative))
    result["missing"] = sorted(registered - seen)
    return result


def check(storage, data, selected=()):
    """Report existence separately from digest verification."""
    unknown = set(selected) - {p["id"] for p in data["papers"]} - {"all"}
    if unknown:
        raise ValueError(f"论文不存在 {unknown}")
    files = []
    for paper in data["papers"]:
        for entry in paper["files"]:
            info = inspect_path(storage, entry["path"])
            info["hash"] = "unverified"
            if (paper["id"] in selected or "all" in selected) and info["state"] in (
                    "online_only", "local"):
                try:
                    info["sha256"] = file_hash(storage.path(entry["path"]))
                    if "sha256" not in entry:
                        info["hash"] = "no_baseline"
                    else:
                        info["hash"] = ("match" if info["sha256"] == entry["sha256"]
                                        else "mismatch")
                except OSError as exc:
                    info.update(state="unverified", error=str(exc))
            files.append(info)
    notes = [inspect_path(storage, n["path"]) for n in data["notes"]]
    issues = storage.conflicts()
    for directory in data["collections"].values():
        if not storage.path(directory).is_dir():
            issues.append(directory)
    issues.extend(item["path"] for item in files + notes
                  if item["state"] in ("missing", "unverified")
                  or item.get("hash") == "mismatch")
    return {"revision": data["revision"], "papers": len(data["papers"]),
            "files": files, "notes": notes, "issues": issues}
