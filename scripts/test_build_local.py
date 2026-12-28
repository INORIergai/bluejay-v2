import json
import runpy
import subprocess
from pathlib import Path

import tempfile
from unittest import TestCase


def check(tmp_path):
    stage = runpy.run_path(str(Path(__file__).with_name("build-local.py")))["stage"]
    repo = tmp_path / "repo"
    patches = repo / "vendor/patches"
    patches.mkdir(parents=True)
    (repo / "distribution").mkdir()
    (repo / "distribution/value").write_bytes(b"base\n")
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "add", "distribution"], cwd=repo, check=True)
    subprocess.run(["git", "-c", "user.name=test", "-c", "user.email=test@example.invalid",
                    "commit", "-qm", "base"], cwd=repo, check=True)
    for name, old, new in [("02", "first", "last"), ("01", "base", "first")]:
        (patches / (name + ".patch")).write_bytes(
            f"--- a/distribution/value\n+++ b/distribution/value\n@@ -1 +1 @@\n-{old}\n+{new}\n".encode())
    for run in ("one", "two"):
        dest = tmp_path / run
        stage(repo, dest)
        assert (dest / "distribution/value").read_bytes() == b"last\n"
        audit = json.loads((dest / "distribution/local-build.json").read_text())
        assert list(audit["patches"]) == ["01.patch", "02.patch"]
    assert (repo / "distribution/value").read_bytes() == b"base\n"
    (patches / "01.patch").unlink()
    with TestCase().assertRaises(subprocess.CalledProcessError):
        stage(repo, tmp_path / "bad")


def test_clean_ordered_build_and_conflict():
    with tempfile.TemporaryDirectory() as folder:
        check(Path(folder))


if __name__ == "__main__":
    test_clean_ordered_build_and_conflict()
