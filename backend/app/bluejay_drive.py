"""Read-only Linux adapter for IT-provisioned personal M: mounts."""
import os
import re
import stat
from contextlib import ExitStack
from pathlib import Path

ROOT = Path("/mnt/bluejay-m")
TEXT = {".txt", ".md", ".csv", ".json"}
LIMIT = 65536


def components(tenant, owner, path):
    if not all(re.fullmatch(r"[A-Za-z0-9_-]{1,100}", key) for key in (tenant, owner)):
        raise ValueError("Invalid identity")
    path = path.replace("\\", "/")
    if path[:3].upper() != "M:/":
        raise ValueError("Expected M drive")
    parts = path[3:].removesuffix("/").split("/") if path[3:] else []
    if len(parts) > 16 or any(not re.fullmatch(r"[\w -][\w .()-]{0,199}", p)
                              or p.endswith((" ", ".")) for p in parts):
        raise ValueError("Invalid path")
    return [tenant, owner, *parts]


def read_drive(tenant, owner, path):
    parts = components(tenant, owner, path)
    if not hasattr(os, "O_NOFOLLOW") or ROOT.resolve(strict=True) != ROOT:
        raise ValueError("Mount unavailable")
    # Pin each directory while traversing. Never resolve a user-supplied link.
    with ExitStack() as stack:
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        fd = os.open(ROOT, flags | os.O_DIRECTORY)
        stack.callback(os.close, fd)
        for i, part in enumerate(parts):
            directory = i < 2 or i < len(parts) - 1
            fd = os.open(part, flags | (os.O_DIRECTORY if directory else 0), dir_fd=fd)
            stack.callback(os.close, fd)
            output = i >= 2 and parts[2] == OUTPUT
            if i >= 1 and not output and not os.fstatvfs(fd).f_flag & os.ST_RDONLY:
                raise ValueError("Read-only mount required")
        info = os.fstat(fd)
        if stat.S_ISDIR(info.st_mode):
            entries = []
            with os.scandir(fd) as items:
                for item in items:
                    if item.name.startswith("."):
                        continue
                    if item.is_dir(follow_symlinks=False):
                        entries.append(item.name + "/")
                    elif item.is_file(follow_symlinks=False) and Path(item.name).suffix.lower() in TEXT:
                        entries.append(item.name)
                    if len(entries) == 100:
                        break
            return {"entries": sorted(entries), "limit": 100}
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                or Path(parts[-1]).suffix.lower() not in TEXT or info.st_size > LIMIT):
            raise ValueError("Unsupported file")
        with os.fdopen(fd, "rb", closefd=False) as stream:
            data = stream.read(LIMIT + 1)
        if len(data) > LIMIT or b"\0" in data:
            raise ValueError("Invalid text")
        return {"content": data.decode("utf-8-sig")}

OUTPUT = "_agent_output"
MAX_EXPORT = 16 * 1024 * 1024


def write_target(tenant, owner, path, data=None, *, check_only=False):
    """Require an explicit writable submount below an immutable personal root."""
    parts = components(tenant, owner, path)
    if (len(parts) < 4 or parts[2] != OUTPUT or not hasattr(os, "O_NOFOLLOW")
            or ROOT.resolve(strict=True) != ROOT or path.endswith(("/", "\\"))):
        raise ValueError("Invalid personal output")
    for part in parts[3:]:
        if re.fullmatch(r"(?i)(con|aux|prn|nul|com\d|lpt\d) *(?:\..*)?", part):
            raise ValueError("Reserved name")
    if data is not None and len(data) > MAX_EXPORT:
        raise ValueError("Export too large")
    with ExitStack() as stack:
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY
        fd = os.open(ROOT, flags)
        stack.callback(os.close, fd)
        for i, part in enumerate(parts[:-1]):
            fd = os.open(part, flags, dir_fd=fd)
            stack.callback(os.close, fd)
            readonly = bool(os.fstatvfs(fd).f_flag & os.ST_RDONLY)
            if (i == 1 and not readonly) or (i >= 2 and readonly):
                raise ValueError("Personal root must be read-only and output separately mounted")
        name = parts[-1]
        if check_only:
            try:
                os.stat(name, dir_fd=fd, follow_symlinks=False)
            except FileNotFoundError:
                return
            raise ValueError("Target already exists")
        if data is None:
            os.mkdir(name, mode=0o700, dir_fd=fd)
            return
        # Never truncate or replace an existing object, even after confirmation.
        out = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                      0o600, dir_fd=fd)
        with os.fdopen(out, "wb") as stream:
            if stream.write(data) != len(data):
                raise OSError("Incomplete write")
            stream.flush()
            os.fsync(stream.fileno())
