#!/usr/bin/env bash
# Verify a Workstation integration checkout with its locked development dependencies.
set -euo pipefail

if [[ $# -gt 1 || ( $# -eq 1 && "$1" != --release ) ]]; then
    printf 'Usage: %s [--release]\n' "$0" >&2
    exit 2
fi
if [[ $# -eq 1 ]]; then
    : "${GUIYI_ISOLATED_MIGRATION_DATABASE_URL:?Set an isolated PostgreSQL test URL for the release checks}"
fi

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
api="$root/services/quant-api"
web="$root/apps/quant-web"
python="$api/.venv/bin/python"
cd "$root"

scratch="$(mktemp -d "${TMPDIR:-/tmp}/guiyi-workstation-check.XXXXXX")"
trap 'rm -rf -- "$scratch"' EXIT
export GUIYI_BACKTEST_STORE="$scratch/backtests.sqlite3"
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$root:$api"
unset GUIYI_BACKTEST_PLUS_PYTHON GUIYI_BACKTEST_PLUS_BUNDLE GUIYI_BACKTEST_PLUS_COST_PROFILE
# Redis integration cases require an executor-owned disposable instance.
unset GUIYI_TEST_REDIS_PORT GUIYI_ISOLATED_REDIS_URL

uv lock --check --offline --project "$api"
"$python" -B - "$api/quant-core-release.toml" <<'PY'
from importlib.metadata import version
from pathlib import Path
import sys
import tomllib

from app.version import APP_VERSION

with Path(sys.argv[1]).open("rb") as source:
    core = tomllib.load(source)
if version("quant-api") != APP_VERSION or version(core["package"]) != core["version"]:
    raise SystemExit("Installed API or Quant Core version differs from the integration checkout")
PY

"$python" -B -m pytest -q -p no:cacheprovider \
    "$api/tests/newow/test_market_newow_product_api.py" \
    "$api/tests/newow/test_product_service.py" \
    "$api/tests/reference_trading/test_query.py" \
    "$api/tests/test_workstation_historical_chart.py" \
    "$api/tests/backtest_center" \
    "$api/tests/test_runtime_market_source_handover.py" \
    "$api/tests/test_runtime_minute_scope_cutover.py" \
    "$api/tests/test_runtime_release_finish.py" \
    "$api/tests/test_strategy_center.py" \
    "$api/tests/reference_trading/test_reference_cli.py" \
    "$api/tests/test_market_messages.py" \
    "$api/tests/data_foundation/test_minute_night_recovery.py" \
    "$api/tests/test_reference_worker_retired.py" \
    "$api/tests/test_subing_paper_formal_source.py" \
    "$api/tests/test_simnow_controlled_market.py" \
    "$api/tests/test_runtime_workstation_forward.py" \
    "$api/tests/test_workstation_port_release.py"
pnpm --dir "$web" test

if [[ $# -eq 1 ]]; then
    "$python" -B -m pytest -q -p no:cacheprovider \
        "$api/tests/alembic/test_trade_journal.py" \
        "$api/tests/alembic/test_statistics_research_store.py"
    pnpm --dir "$web" install --frozen-lockfile --offline
    VITE_GUIYI_MARKET_FOUNDATION=1 pnpm --dir "$web" build
    PLAYWRIGHT_BASE_URL=http://127.0.0.1:5182 PLAYWRIGHT_PORT=5182 \
        PLAYWRIGHT_SKIP_WEBSERVER= PLAYWRIGHT_CANDIDATE_PREVIEW=0 \
        pnpm --dir "$web" test:e2e \
        e2e/newow-indicators.spec.mjs
    PLAYWRIGHT_BASE_URL=http://127.0.0.1:5182 PLAYWRIGHT_PORT=5182 \
        PLAYWRIGHT_SKIP_WEBSERVER= PLAYWRIGHT_CANDIDATE_PREVIEW=0 \
        pnpm --dir "$web" test:e2e e2e/pc-workstation.spec.mjs \
        --grep 'free chart|Free chart|execution layer diagnostics|operations lists'
    uv build --project "$api" --no-sources --offline --out-dir "$scratch/api-dist"
fi
