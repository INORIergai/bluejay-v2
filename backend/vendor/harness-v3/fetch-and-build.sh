#!/usr/bin/env bash
# Fetch, patch and build the Harness v3 engine (upstream deepseek-harness) into a target directory.
# Used by CI's sealed E2E and by developers setting up a dev stack.
#
#   backend/vendor/harness-v3/fetch-and-build.sh <target-dir> [git-ref]
#
# Requires node >= 22.19 and pnpm (corepack enable). Idempotent: skips the clone when the
# target already has apps/cli/lib/bin.js unless FORCE=1.
set -euo pipefail
TARGET="${1:?target dir}"
HERE="$(cd "$(dirname "$0")" && pwd)"
REF="${2:-$(cat "$HERE/REF")}"
check_version() {
  python3 "$HERE/check-version.py" "$TARGET" "$REF"
}

if [[ -f "$TARGET/apps/cli/lib/bin.js" && "${FORCE:-0}" != "1" ]]; then
  check_version
  echo "engine already built at $TARGET"; python3 "$HERE/patch-null-tool-call-chunks.py" "$TARGET"; exit 0
fi
mkdir -p "$(dirname "$TARGET")"
if [[ ! -d "$TARGET/.git" && ! -f "$TARGET/package.json" ]]; then
  git clone --depth 1 --branch "$REF" https://github.com/deepseek-ai/deepseek-harness.git "$TARGET"
fi
check_version
cd "$TARGET"
TARGET="$PWD"
corepack enable >/dev/null 2>&1 || true
pnpm install --frozen-lockfile
pnpm run build:lib
python3 "$HERE/patch-null-tool-call-chunks.py" "$TARGET"
check_version
node apps/cli/lib/bin.js --version
