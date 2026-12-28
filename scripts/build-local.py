"""Build an isolated local variant from committed sources and trusted private patches."""
import hashlib
import json
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path


def stage(repo, dest):
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()
    archive = dest.parent / "source.tar"
    subprocess.run(["git", "-c", "core.autocrlf=false", "archive", "-o", archive, revision],
                   cwd=repo, check=True)
    with tarfile.open(archive) as source:
        source.extractall(dest, filter="data")
    patches = {}
    for patch in sorted((repo / "vendor/patches").glob("*.patch")):
        if patch.is_symlink() or not patch.is_file():
            raise ValueError(patch.name)
        data = patch.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        print(digest, patch.name, flush=True)
        subprocess.run(["git", "-c", "core.autocrlf=false", "apply", "--whitespace=error", "-"], cwd=dest, input=data, check=True)
        patches[patch.name] = digest
    manifest = {"revision": revision, "patches": patches}
    (dest / "distribution/local-build.json").write_text(json.dumps(manifest, indent=2), encoding="utf8")


if __name__ == "__main__":
    repo = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory() as folder:
        dest = Path(folder) / "source"
        stage(repo, dest)
        if sys.argv[1:] != ["--check"]:
            if sys.argv[1:]:
                raise SystemExit("Usage: python scripts/build-local.py [--check]")
            shutil.copyfile(repo / "dsh-42235f12.tar.gz", dest / "dsh-42235f12.tar.gz")
            subprocess.run(["docker", "build", "--target", "app", "-t", "bluejay-v2:2.0.0-rc9-local", "."],
                           cwd=dest, check=True)
