"""Build or verify the isolated Linux candidate. Never replace the RC7 checkout."""

import argparse
import hashlib
import json
import platform
import subprocess
import sys
import tarfile
from pathlib import Path

COMMIT = "42235f1263a2e7bd2e07617d27f498dcbb77a261"
SHA256 = "a8d8272405fa27f59e688aaa9a3747f70c0ed8db6b47e54328a250ae69437c94"
VERSION = "0.3.0-rc.5"
NODE = "v26.13.1"
PNPM = "11.28.5"


def require(actual, expected):
    if actual != expected:
        raise SystemExit(f"Expected {expected!r}, got {actual!r}")


def unpack(archive: Path, target: Path):
    with archive.open("rb") as stream:
        require(hashlib.file_digest(stream, "sha256").hexdigest(), SHA256)
    # An existing checkout or volume must never receive a partial overwrite.
    if target.exists() or target.is_symlink():
        raise SystemExit("Choose a new candidate directory")
    with tarfile.open(archive, "r:gz") as source:
        prefix = f"deepseek-harness-{COMMIT}"
        if any(m.name.split("/")[0] != prefix for m in source):
            raise SystemExit("Unexpected archive root")
        import tempfile

        with tempfile.TemporaryDirectory(dir=target.parent) as staging:
            source.extractall(staging, filter="data")
            (Path(staging) / prefix).rename(target)


def verify_sources(root):
    for path in (root / "package.json", root / "apps/cli/package.json"):
        manifest = json.loads(path.read_text(encoding="utf-8"))
        require(manifest["version"], VERSION)
    require(json.loads((root / "package.json").read_text())["packageManager"], f"pnpm@{PNPM}")
    require((root / "LICENSE").read_text().splitlines()[0], "MIT License")
    require(subprocess.check_output(["node", "-v"], text=True).strip(), NODE)


def build(root, offline=False):
    require(subprocess.check_output(["pnpm", "--version"], cwd=root, text=True).strip(), PNPM)
    subprocess.run(
        ["pnpm", "install", "--frozen-lockfile", "--ignore-scripts", *(["--offline"] if offline else [])], cwd=root, check=True
    )
    # The headless CLI does not need the desktop, website or public provider bootstrap.
    subprocess.run(["node", "native/system/scripts/build.ts"], cwd=root, check=True)
    subprocess.run(
        ["pnpm", "exec", "tsx", "scripts/compile-referenced-projects.ts", "host-libraries"],
        cwd=root,
        check=True,
    )


def verify_runtime(root):
    require(
        subprocess.check_output(
            ["node", "apps/cli/lib/bin.js", "--version"], text=True, cwd=root
        ).strip(),
        VERSION,
    )
    native = root / "native/system/packages/linux-x64/bin"
    subprocess.run(
        ["node", "-e", "require(process.argv[1])", str(native / "glibc/system.node")], check=True
    )
    subprocess.run([str(native / "landlock-run"), "--probe"], check=True)
    print(f"Verified Linux DSH {VERSION} under {root}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--archive", type=Path, help="Build from the pinned source archive")
    mode.add_argument("--verify", action="store_true", help="Check manifests and runtime only")
    parser.add_argument("--offline", action="store_true")
    args = parser.parse_args()
    require((sys.platform, platform.machine()), ("linux", "x86_64"))
    directory = args.directory.absolute()
    if args.archive:
        unpack(args.archive, directory)
    verify_sources(directory)
    if args.archive:
        build(directory, args.offline)
    verify_runtime(directory)
