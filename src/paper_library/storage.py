"""Library-relative filesystem access and per-machine state."""

from contextlib import contextmanager
import hashlib
import json
import ntpath
import os
from pathlib import Path, PureWindowsPath
import re
import stat
import tempfile


INBOX = "00_待读论文"
CATALOG = "library.json"
RESERVED_ROOT_NAMES = frozenset({
    "index.html", "library.json", "readme.md", "readme.legacy.md",
})
CONFLICT_COPY = re.compile(r"library[ ._(-].*\.json$", re.I)


def conflict_copy(name):
    """Whether a root name is a catalog conflict copy."""
    return bool(CONFLICT_COPY.match(name)) and name.casefold() != CATALOG


def reserved_root_name(name):
    """Whether a name is reserved for a root file or conflict copy."""
    return (name.casefold() in RESERVED_ROOT_NAMES or conflict_copy(name))


def home_dir():
    """Keep private state outside the synced library."""
    default = Path(os.getenv("LOCALAPPDATA", Path.home() / ".local/share"))
    return Path(os.getenv("PAPERS_HOME", default / "PaperLibrary")).resolve()


def encode(data):
    return (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode()


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def atomic_write(path, raw):
    """Replace only after the complete file has reached disk."""
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temp = Path(stream.name)
        try:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        except BaseException:
            stream.close()
            temp.unlink(missing_ok=True)
            raise
    try:
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def online_only(info):
    # Windows FILE_ATTRIBUTE_OFFLINE, RECALL_ON_OPEN, RECALL_ON_DATA_ACCESS.
    return bool(getattr(info, "st_file_attributes", 0) & 0x441000)


def fingerprint(path):
    info = path.stat()
    if not stat.S_ISREG(info.st_mode):
        raise ValueError(f"非普通文件 {path}")
    return {"size": info.st_size, "mtime_ns": info.st_mtime_ns,
            "state": "online_only" if online_only(info) else "local"}


def file_hash(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def valid_part(name):
    reserved = (ntpath.isreserved(name) if hasattr(ntpath, "isreserved")
                else PureWindowsPath(name).is_reserved())
    return (name and not reserved and not name.endswith((" ", "."))
            and not re.search(r'[<>:"/\\|?*\x00-\x1f]', name)
            and len(name.encode("utf-16-le")) <= 510)


class LibraryStorage:
    """Guard the library boundary, including links and Windows path aliases."""

    def __init__(self, root):
        self.root = Path(root).expanduser().resolve(strict=True)
        with os.scandir(self.root):
            pass
        base = home_dir()
        if base.is_relative_to(self.root) or self.root.is_relative_to(base):
            raise ValueError("请选择独立于工作目录 PAPERS_HOME 的库根目录")
        self.work = base / digest(os.path.normcase(str(self.root)).encode())[:24]

    def path(self, relative):
        if not isinstance(relative, str) or not all(
                valid_part(part) for part in relative.split("/")):
            raise ValueError(f"非法相对路径 {relative!r}")
        path = self.root / relative
        if not path.resolve().is_relative_to(self.root):
            raise ValueError(f"链接越过库根 {relative}")
        return path

    def list_files(self, folder=None):
        return sorted((self.path(folder) if folder else self.root).iterdir(),
                      key=lambda item: item.name.casefold())

    def open_file(self, relative):
        """Return a read-only stream. The caller owns the stream."""
        return self.path(relative).open("rb")

    def read_json(self, relative):
        with self.open_file(relative) as stream:
            return json.load(stream)

    def write_json(self, relative, data):
        atomic_write(self.path(relative), encode(data))

    def conflicts(self):
        return [p.name for p in self.list_files() if conflict_copy(p.name)]

    @contextmanager
    def lock(self):
        """OS releases the advisory lock even after process termination."""
        if not os.access(self.root, os.W_OK):
            raise PermissionError(f"库目录不可写 {self.root}")
        self.work.mkdir(parents=True, exist_ok=True)
        with (self.work / "writer.lock").open("a+b") as stream:
            try:
                if os.name == "nt":
                    import msvcrt
                    stream.seek(0)
                    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                raise ValueError("另一写入任务正在运行") from exc
            if copies := self.conflicts():
                raise ValueError(f"检测到目录冲突副本 {copies}")
            yield
