#!/usr/bin/env bash
# Build the opt-in Market release in the checkout supplied by the release operator.
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
case "${1:-}" in
    "") ;;
    --data-only)
        [[ "$#" == 1 ]]
        PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$root/services/quant-api" python3 - "$root" <<'PYCODE'
from pathlib import Path
import sys

from app.market_release_identity import MARKET_TAG_PREFIX
from app.market_version import MARKET_RELEASE_VERSION
from app.runtime_bindings import _git, market_start_preimage, verify_release

root = Path(sys.argv[1])
tag = MARKET_TAG_PREFIX + MARKET_RELEASE_VERSION
if root.name != "release-" + tag.replace("/", "-"):
    raise SystemExit("MARKET_BUILD_RELEASE_DIRECTORY_REQUIRED")
verify_release(root, tag, _git(root, "rev-parse", "HEAD"))
registry, _, _ = market_start_preimage()
if registry and any(Path(binding.root) == root for binding in registry.services.values()):
    raise SystemExit("MARKET_BUILD_ACTIVE_RELEASE")
print(tag)
PYCODE
        exec /bin/bash "$root/services/market-foundation/build-candidate.sh" "$(git -C "$root" rev-parse HEAD)"
        ;;
    *) exit 64 ;;
esac
bash "$root/services/market-foundation/build-candidate.sh" "$(git -C "$root" rev-parse HEAD)"
VITE_GUIYI_MARKET_FOUNDATION=1 pnpm --dir "$root/apps/quant-web" run build
