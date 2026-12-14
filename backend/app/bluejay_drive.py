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
            if i >= 1 and not os.fstatvfs(fd).f_flag & os.ST_RDONLY:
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
