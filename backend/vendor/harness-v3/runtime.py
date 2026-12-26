"""Assemble only the pinned Linux sdk-minimal runtime and its local imports."""
import json
import os
import shutil
import sys
from pathlib import Path
from urllib.parse import unquote

from candidate import verify_sources, verify_runtime

root, out = (Path(p).resolve() for p in sys.argv[1:])
verify_sources(root)
out.mkdir()
files = {Path(unquote(s)) for s in Path(__file__).with_name("runtime-files.txt").read_text().splitlines()}
files.update(map(Path, ["packages/bundle/sdk-minimal/cordis.patch.yml", "packages/bundle/sdk-minimal/lib/index.js", "package.json", "LICENSE", "native/system/packages/linux-x64/bin/landlock-run"]))
packages = set()
for item in files.copy():
    if item.is_absolute() or ".." in item.parts or not (root/item).resolve().is_relative_to(root):
        raise ValueError(item)
    for parent in item.parents:
        if (root/parent/"package.json").is_file():
            packages.add(parent)
            files.add(parent/"package.json")
            if (root/parent/"LICENSE").is_file():
                files.add(parent/"LICENSE")
            if parent.name.startswith("@") or (parent/"node_modules").parts.count("node_modules") == 1:
                break

licenses = {}
for package in packages:
    manifest = json.loads((root/package/"package.json").read_text())
    name = manifest.get("name")
    if name and name.startswith("@deepseek-ai/") and package.parts and package.parts[0] != "node_modules":
        link = out/"node_modules"/name
        link.parent.mkdir(parents=True, exist_ok=True)
        if not link.is_symlink():
            link.symlink_to(os.path.relpath(out/package,link.parent))
    if name:
        licenses[name] = manifest.get("license")
    for f in (root/package).iterdir():
        if f.is_file() and f.name.lower().startswith(("licen", "notice", "copyright")):
            files.add(f.relative_to(root))
for item in files:
    dst = out/item
    dst.parent.mkdir(parents=True, exist_ok=True)
    if "/pi-ai/dist/providers/data/" in item.as_posix() and item.suffix == ".json":
        dst.write_text("{}")
    else:
        shutil.copy2(root/item, dst)
shutil.copytree(root/"python/sdk/src", out/"python/sdk/src", ignore=shutil.ignore_patterns("__pycache__"))
# Only preserve relative package links whose actual targets survived filtering.
for directory, dirs, names in os.walk(root):
    here = Path(directory)
    for child in dirs:
        src = here/child
        if not src.is_symlink() or "node_modules" not in src.parts:
            continue
        target = src.resolve()
        if not target.is_relative_to(root) or not (out/target.relative_to(root)/"package.json").is_file():
            continue
        dst = out/src.relative_to(root)
        dst.parent.mkdir(parents=True, exist_ok=True)
        if not dst.is_symlink():
            dst.symlink_to(os.path.relpath(target, here))
for package, license_name in licenses.items():
    if license_name not in ("MIT", "ISC", "Apache-2.0", "BSD-3-Clause"):
        raise ValueError(f"Unreviewed license for {package}")
(out/"runtime-licenses.json").write_text(json.dumps(licenses, sort_keys=True, indent=2))
print(len(licenses), sorted({str(v) for v in licenses.values()}))
verify_runtime(out)
