#!/usr/bin/env bash
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [[ "${1:-}" == "--business" ]]; then
  shift
  exec python3 "${SCRIPT_DIR}/business-status.py" "$@"
fi
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/../../.." && pwd)"
AGENT_DIR="${HOME}/Library/LaunchAgents"
API_LABEL="com.guiyi.quant-api"
labels=(
  com.guiyi.quant-api
  com.guiyi.quant-web
  com.guiyi.quant-live
  com.guiyi.quant-after-market
  com.guiyi.quant-late-provider-recovery
)
failed=0

plist_root() {
  local label="$1"
  local plist="${AGENT_DIR}/${label}.plist"
  if [[ ! -f "$plist" ]]; then
    printf 'missing'
    return 0
  fi
  plutil -extract EnvironmentVariables.GUIYI_PROJECT_ROOT raw -o - "$plist" 2>/dev/null || printf 'unknown'
}

record_failure() {
  failed=$((failed + 1))
}

printf '[local-services-status] readonly=true\n'
printf '[local-services-status] inspector_repo=%s\n' "$PROJECT_ROOT"
# Resolve the registered API before inspecting legacy labels. Never execute a
# registry-provided path. The inspector's isolated interpreter verifies each binding.
registry="$HOME/Library/Application Support/GuiyiQuant/service-bindings.json"
if [[ -e "$registry" || -L "$registry" ]]; then
  inspector="$PROJECT_ROOT/services/quant-api/.venv/bin/python"
  if [[ ! -x "$inspector" ]] || ! runtime_root="$("$inspector" -IB -c '
from app.runtime_bindings import read_bindings
print(read_bindings().services["api"].root)
' 2>/dev/null)"; then
    printf '[local-services-status] registry=unknown overall=failed\n'
    exit 1
  fi
  printf '[local-services-status] supervised_runtime_root=%s\n' "$runtime_root"
  exec "$inspector" -IB -m app.runtime_deployment status
fi

runtime_root="$(plist_root "$API_LABEL")"
printf '[local-services-status] supervised_runtime_root=%s\n' "$runtime_root"

runtime_checkout_commit=unknown
runtime_checkout_detached=unknown
runtime_checkout_clean=unknown
if [[ "$runtime_root" == "missing" || "$runtime_root" == "unknown" || ! -d "$runtime_root" ]]; then
  record_failure
elif git -C "$runtime_root" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
  runtime_checkout_commit="$(git -C "$runtime_root" rev-parse HEAD 2>/dev/null || printf 'unknown')"
  if git -C "$runtime_root" symbolic-ref -q HEAD >/dev/null 2>&1; then
    runtime_checkout_detached=false
  else
    runtime_checkout_detached=true
  fi
  if [[ -z "$(git -C "$runtime_root" status --porcelain 2>/dev/null)" ]]; then
    runtime_checkout_clean=true
  else
    runtime_checkout_clean=false
  fi
else
  record_failure
fi
printf '[local-services-status] runtime_checkout_commit=%s\n' "${runtime_checkout_commit:0:8}"
printf '[local-services-status] runtime_checkout_detached=%s\n' "$runtime_checkout_detached"
printf '[local-services-status] runtime_checkout_clean=%s\n' "$runtime_checkout_clean"
[[ "$runtime_checkout_commit" != "unknown" && "$runtime_checkout_detached" == "true" && "$runtime_checkout_clean" == "true" ]] || record_failure

marker_enabled=false
if [[ "$runtime_root" != "missing" && "$runtime_root" != "unknown" && -f "$runtime_root/.run/market-runtime-enabled" ]]; then
  marker_enabled=true
fi
printf '[local-services-status] market_runtime_enabled=%s\n' "$marker_enabled"

reference_marker="$runtime_root/.run/reference-worker-enabled"
reference_worker_enabled=false
if [[ -e "$reference_marker" || -L "$reference_marker" ]]; then
  if [[ -f "$reference_marker" && ! -L "$reference_marker" ]] \
    && [[ "$(stat -f '%Lp' "$reference_marker" 2>/dev/null)" == "600" ]] \
    && [[ "$(stat -f '%u' "$reference_marker" 2>/dev/null)" == "$(id -u)" ]] \
    && cmp -s "$reference_marker" <(printf 'enabled\n'); then
    reference_worker_enabled=true
  else
    reference_worker_enabled=invalid
    record_failure
  fi
fi
printf '[local-services-status] reference_worker_enabled=%s\n' "$reference_worker_enabled"
if [[ "$reference_worker_enabled" == "true" || -e "$AGENT_DIR/com.guiyi.quant-reference-worker.plist" || -L "$AGENT_DIR/com.guiyi.quant-reference-worker.plist" ]]; then
  labels+=(com.guiyi.quant-reference-worker)
  if [[ "$reference_worker_enabled" != "true" ]]; then
    printf '[local-services-status] reference_worker_orphan_plist=true\n'
    record_failure
  fi
fi

home_projection_marker="$runtime_root/.run/home-projection-enabled"
home_projection_enabled=false
if [[ -e "$home_projection_marker" || -L "$home_projection_marker" ]]; then
  if [[ -f "$home_projection_marker" && ! -L "$home_projection_marker" ]] \
    && [[ "$(stat -f '%Lp' "$home_projection_marker" 2>/dev/null)" == "600" ]] \
    && [[ "$(stat -f '%u' "$home_projection_marker" 2>/dev/null)" == "$(id -u)" ]] \
    && cmp -s "$home_projection_marker" <(printf 'enabled\n'); then
    home_projection_enabled=true
  else
    home_projection_enabled=invalid
    record_failure
  fi
fi
printf '[local-services-status] home_projection_enabled=%s\n' "$home_projection_enabled"
if [[ "$home_projection_enabled" == "true" || -e "$AGENT_DIR/com.guiyi.quant-home-projection.plist" || -L "$AGENT_DIR/com.guiyi.quant-home-projection.plist" ]]; then
  labels+=(com.guiyi.quant-home-projection)
  if [[ "$home_projection_enabled" != "true" ]]; then
    printf '[local-services-status] home_projection_orphan_plist=true\n'
    record_failure
  fi
fi

for label in "${labels[@]}"; do
  root="$(plist_root "$label")"
  required=false
  case "$label" in
    com.guiyi.quant-api|com.guiyi.quant-web) required=true ;;
    com.guiyi.quant-live|com.guiyi.quant-after-market|com.guiyi.quant-late-provider-recovery) [[ "$marker_enabled" == "true" ]] && required=true ;;
    com.guiyi.quant-reference-worker) [[ "$reference_worker_enabled" == "true" ]] && required=true ;;
    com.guiyi.quant-home-projection) [[ "$home_projection_enabled" == "true" ]] && required=true ;;
  esac

  if [[ "$root" != "missing" && "$root" != "$runtime_root" ]]; then
    printf '[local-services-status] %s root_mismatch root=%s\n' "$label" "$root"
    record_failure
  elif [[ "$root" == "missing" && "$required" == "true" ]]; then
    printf '[local-services-status] %s missing plist=missing\n' "$label"
    record_failure
    continue
  fi

  if launch_output="$(launchctl print "gui/$UID/$label" 2>/dev/null)"; then
    state="$(printf '%s\n' "$launch_output" | sed -n 's/^[[:space:]]*state = //p' | head -1)"
    state="${state:-unknown}"
    state="${state// /_}"
    loaded_root="$(printf '%s\n' "$launch_output" | sed -n 's/^[[:space:]]*GUIYI_PROJECT_ROOT => //p' | head -1)"
    loaded_root="${loaded_root:-unknown}"
    loaded_commit="$(printf '%s\n' "$launch_output" | sed -n 's/^[[:space:]]*GUIYI_RUNTIME_COMMIT => //p' | head -1)"
    loaded_commit="${loaded_commit:-unknown}"
    printf '[local-services-status] %s loaded state=%s root=%s loaded_commit=%s\n' "$label" "$state" "$loaded_root" "${loaded_commit:0:8}"
    if [[ "$loaded_root" != "$runtime_root" ]]; then
      printf '[local-services-status] %s loaded_root_mismatch configured_root=%s\n' "$label" "$root"
      record_failure
    fi
    if [[ "$loaded_commit" != "$runtime_checkout_commit" ]]; then
      printf '[local-services-status] %s commit_mismatch checkout_commit=%s loaded_commit=%s\n' "$label" "${runtime_checkout_commit:0:8}" "${loaded_commit:0:8}"
      record_failure
    fi
    if [[ "$required" == "true" && "$label" != "com.guiyi.quant-after-market" && "$label" != "com.guiyi.quant-late-provider-recovery" && "$state" != "running" ]]; then
      record_failure
    fi
  else
    printf '[local-services-status] %s missing root=%s\n' "$label" "$root"
    [[ "$required" == "true" ]] && record_failure
  fi
done

check_http_200() {
  local name="$1" url="$2" status
  status="$(curl -sS --max-time 5 -o /dev/null -w '%{http_code}' "$url" 2>/dev/null || true)"
  printf '[local-services-status] health.%s status=%s\n' "$name" "${status:-000}"
  [[ "$status" == "200" ]] || record_failure
}

check_http_200 api http://127.0.0.1:8000/api/health
check_http_200 web http://127.0.0.1:5173/

runtime_payload="$(curl -sS --max-time 5 http://127.0.0.1:8000/api/runtime/health 2>/dev/null || true)"
if python3 -c 'import json, sys; p=json.loads(sys.argv[1]); raise SystemExit(0 if p.get("status") == "ok" and p.get("readonly") is True else 1)' "$runtime_payload" >/dev/null 2>&1; then
  printf '[local-services-status] health.runtime status=ok readonly=true\n'
else
  printf '[local-services-status] health.runtime status=failed\n'
  record_failure
fi

# Only bounded API health fields are printed; arbitrary JSON/exception text is never logged.
python3 - "$runtime_payload" <<'PY'
import json
import re
import sys
try:
    components = json.loads(sys.argv[1]).get("components", {})
    current = components.get("after_market", {}).get("current_run") or {}
    stage = current.get("stage")
    stages = {"calendar", "rqdata_readiness", "planning", "reading", "provider", "publishing", "aggregation",
              "canonical_updated", "live_reconciliation", "live_cleanup", "projection", "retry_wait"}
    if isinstance(stage, str) and stage in stages:
        attempt = current.get("attempt")
        symbol = current.get("current_symbol")
        count = current.get("counters", {}).get(stage, {}).get("completed")
        attempt = attempt if type(attempt) is int and attempt in {0, 1, 2} else "unknown"
        symbol = symbol if isinstance(symbol, str) and re.fullmatch(r"[a-z]{1,4}", symbol) else "unknown"
        count = count if type(count) is int and count >= 0 else "unknown"
        print(f"[local-services-status] after_market stage={stage} attempt={attempt} symbol={symbol} completed_operations={count}")
    weekly = components.get("weekly_audit") or {}
    status = weekly.get("status", "not_run")
    statuses = {"disabled", "not_run", "missed", "running", "passed", "findings", "failed", "skipped_busy", "stuck", "stale", "invalid"}
    status = status if isinstance(status, str) and status in statuses else "invalid"
    through, findings = weekly.get("through"), weekly.get("finding_count")
    through = through if isinstance(through, str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", through) else "unknown"
    findings = findings if type(findings) is int and findings >= 0 else "unknown"
    print(f"[local-services-status] weekly_audit status={status} through={through} findings={findings}")
except (ValueError, TypeError, AttributeError):
    print("[local-services-status] maintenance_diagnostics=invalid")
PY

if [[ "$failed" -eq 0 ]]; then
  printf '[local-services-status] overall=passed\n'
  exit 0
fi
printf '[local-services-status] overall=failed failures=%s\n' "$failed"
exit 1
