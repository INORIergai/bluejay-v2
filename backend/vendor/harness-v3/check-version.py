"""Reject a mismatched engine checkout before trusting a cached or newly built CLI."""

import json
import sys
from pathlib import Path


def check(root: Path, ref: str) -> None:
    version = ref.removeprefix("dsh-v")
    if not version or version == ref:
        raise ValueError(f"Expected a pinned dsh-v release tag, got {ref!r}")
    for path in (root / "package.json", root / "apps/cli/package.json"):
        found = json.loads(path.read_text(encoding="utf-8")).get("version")
        if found != version:
            raise ValueError(f"DSH mismatch in {path}: expected {version}, found {found!r}")
    print(f"Verified DSH manifests: {ref}")


if __name__ == "__main__":
    pinned = Path(__file__).with_name("REF").read_text(encoding="utf-8").strip()
    check(Path(sys.argv[1]), sys.argv[2] if len(sys.argv) > 2 else pinned)
