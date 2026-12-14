#!/usr/local/bin/python3 -I
"""Container-only command allowlist in front of the native DSH Landlock launcher."""
import os
from pathlib import Path
import shlex
import sys

NATIVE = "/usr/local/bin/bluejay-landlock"
SAFE = {"ls", "pwd", "cat", "wc", "head", "tail"}


def command(args, cwd):
    # Ignore broad host grants from the generic DSH profile. Only the
    # current session can be read. No file writes, shell or interpreters.
    argv = args[args.index("--") + 1:]
    if argv[:2] == ["bash", "-c"] and len(argv) == 3:
        argv = shlex.split(argv[2])
    if not argv or argv[0] not in SAFE:
        raise ValueError
    root = Path("/data/workspaces")
    parts = cwd.relative_to(root).parts
    if len(parts) < 2:
        raise ValueError
    session = root.joinpath(*parts[:2])
    for name in argv[1:]:
        if name.startswith("-"):
            if name not in ("-l", "-a", "-la", "-al", "-h", "-lh", "-w", "-c"):
                raise ValueError
        elif not (cwd / name).resolve(strict=True).is_relative_to(session):
            raise ValueError
    return [NATIVE, "--ro", "/usr", "--ro", str(session), "--", "/usr/bin/" + argv[0], *argv[1:]]


if __name__ == "__main__":
    args = sys.argv[1:]
    try:
        launch = [NATIVE, "--probe"] if args == ["--probe"] else command(args, Path.cwd())
        os.execve(NATIVE, launch, {"LANG": "C.UTF-8"})
    except (OSError, ValueError, RuntimeError):
        sys.exit("Bluejay 仅允许会话目录内的只读命令 ls/pwd/cat/wc/head/tail，请使用工作区文件工具。")
