#!/usr/bin/env bash
set -euo pipefail

PROJECT_ROOT="${GUIYI_PROJECT_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)}"
SERVICE="${1:-}"
preflight_unavailable() {
  printf '%s\n' '{"schema_version":1,"command":"runtime.market-promotion-preflight","status":"blocked","reason":"MARKET_RUNTIME_PROMOTION_STATE_UNAVAILABLE","trading_day":null,"operational_count":0,"snapshot_count":0}'
}
is_passed_preflight_payload() {
  local payload="$1"
  local pattern='^\{"schema_version":1,"command":"runtime.market-promotion-preflight","status":"passed","reason":"(snapshot_ready|before_first_session|after_market_complete|non_trading_interval)","trading_day":(null|"[0-9]{4}-[0-9]{2}-[0-9]{2}"),"operational_count":[0-9]+,"snapshot_count":[0-9]+\}$'
  [[ "$payload" =~ $pattern ]]
}
is_blocked_preflight_payload() {
  local payload="$1"
  local pattern='^\{"schema_version":1,"command":"runtime.market-promotion-preflight","status":"blocked","reason":"(MARKET_RUNTIME_PROMOTION_LIVE_SNAPSHOT_REQUIRED|MARKET_RUNTIME_PROMOTION_LIVE_SNAPSHOT_INVALID|MARKET_RUNTIME_PROMOTION_STATE_UNAVAILABLE)","trading_day":(null|"[0-9]{4}-[0-9]{2}-[0-9]{2}"),"operational_count":[0-9]+,"snapshot_count":[0-9]+\}$'
  [[ "$payload" =~ $pattern ]]
}
if [[ ! -d "$PROJECT_ROOT" ]]; then
  if [[ "$SERVICE" == "market-runtime-preflight" ]]; then
    preflight_unavailable
    exit 1
  fi
  printf '[run-local-service] project root unavailable: %s\n' "$PROJECT_ROOT" >&2
  exit 78
fi
RUNTIME_DIR="${GUIYI_RUNTIME_DIR:-$HOME/Library/Application Support/GuiyiQuant}"
RUNTIME_ENV="${GUIYI_RUNTIME_ENV:-$RUNTIME_DIR/project.env}"
PYTHON_BIN="$PROJECT_ROOT/services/quant-api/.venv/bin/python"
LAUNCHER_ALERT_NOTIFICATION_CONFIG_PATH="${GUIYI_ALERT_NOTIFICATION_CONFIG_PATH:-}"
AUTHORITY_HOME="$HOME"
EXPECTED_AFTER_MARKET_STATUS_SHA256="${GUIYI_EXPECTED_AFTER_MARKET_STATUS_SHA256:-}"

if [[ "$SERVICE" == "market-runtime-preflight" ]]; then
  if [[ ! -x "$PYTHON_BIN" ]]; then
    preflight_unavailable
    exit 1
  fi
  preflight_env=""
  if [[ -f "$RUNTIME_ENV" ]]; then
    preflight_env="$RUNTIME_ENV"
  elif [[ -f "$PROJECT_ROOT/.env" ]]; then
    preflight_env="$PROJECT_ROOT/.env"
  fi
  if preflight_output="$(
    /bin/bash -euo pipefail -c '
      readonly runtime_env="$1"
      readonly python_bin="$2"
      readonly authority_home="$3"
      readonly expected_status_sha256="$4"
      if [[ -n "$runtime_env" ]]; then
        set -a
        source "$runtime_env" >/dev/null 2>&1
        set +a
        if /usr/bin/grep -Fxq '# guiyi-market-source: rqdata_tick' "$runtime_env"; then
          export GUIYI_MARKET_SOURCE=rqdata_tick
        fi
      fi
      export HOME="$authority_home"
      unset GUIYI_AFTER_MARKET_STATUS_PATH
      if [[ -n "$expected_status_sha256" ]]; then
        export GUIYI_EXPECTED_AFTER_MARKET_STATUS_SHA256="$expected_status_sha256"
      else
        unset GUIYI_EXPECTED_AFTER_MARKET_STATUS_SHA256
      fi
      [[ -n "${POSTGRES_PASSWORD:-}" ]] || exit 64
      export REDIS_PASSWORD="${REDIS_PASSWORD:-$POSTGRES_PASSWORD}"
      if [[ -z "${REDIS_URL:-}" || "$REDIS_URL" == "redis://127.0.0.1:6379/0" ]]; then
        export REDIS_URL="redis://:${REDIS_PASSWORD}@127.0.0.1:6379/0"
      fi
      exec "$python_bin" -m app.market_data.runtime_promotion
    ' bash "$preflight_env" "$PYTHON_BIN" "$AUTHORITY_HOME" "$EXPECTED_AFTER_MARKET_STATUS_SHA256" 2>/dev/null
  )"; then
    preflight_result=0
  else
    preflight_result=$?
  fi
  if [[ "$preflight_result" == "0" ]] && is_passed_preflight_payload "$preflight_output"; then
    printf '%s\n' "$preflight_output"
    exit 0
  fi
  if [[ "$preflight_result" != "0" ]] && is_blocked_preflight_payload "$preflight_output"; then
    printf '%s\n' "$preflight_output"
    exit 1
  fi
  if [[ -z "${preflight_output:-}" ]]; then
    preflight_unavailable
    exit 1
  fi
  preflight_unavailable
  exit 1
fi

# Log rotation is a standalone scheduled file operation and needs no DB credentials.
if [[ "$SERVICE" == "log-rotate" ]]; then
  exec /bin/bash "$PROJECT_ROOT/scripts/ops/macos/rotate-local-service-logs.sh"
fi

if [[ -f "$RUNTIME_ENV" ]]; then
  set -a
  # shellcheck disable=SC1091
  source "$RUNTIME_ENV"
  set +a
  # The source marker is a comment so the independently pinned account
  # readers can continue using their unchanged project.env parser.
  if /usr/bin/grep -Fxq '# guiyi-market-source: rqdata_tick' "$RUNTIME_ENV"; then
    export GUIYI_MARKET_SOURCE=rqdata_tick
  fi
elif [[ -f "$PROJECT_ROOT/.env" ]]; then
  set -a
  # shellcheck disable=SC1091
  source "$PROJECT_ROOT/.env"
  set +a
fi

[[ -z "$LAUNCHER_ALERT_NOTIFICATION_CONFIG_PATH" ]] || export GUIYI_ALERT_NOTIFICATION_CONFIG_PATH="$LAUNCHER_ALERT_NOTIFICATION_CONFIG_PATH"

[[ -n "${POSTGRES_PASSWORD:-}" ]] || { printf '[run-local-service] POSTGRES_PASSWORD missing\n' >&2; exit 2; }
export REDIS_PASSWORD="${REDIS_PASSWORD:-$POSTGRES_PASSWORD}"
if [[ -z "${REDIS_URL:-}" || "$REDIS_URL" == "redis://127.0.0.1:6379/0" ]]; then
  export REDIS_URL="redis://:${REDIS_PASSWORD}@127.0.0.1:6379/0"
fi
case "$SERVICE" in
  cohort-plan)
    shift
    export GUIYI_RUNTIME_HANDOVER_ENABLED=1 GUIYI_OBSERVATION_STREAM_ENABLED=1
    exec "$PYTHON_BIN" -m app.runtime_cohort plan "$@"
    ;;
  cohort-apply)
    shift
    export GUIYI_RUNTIME_HANDOVER_ENABLED=1 GUIYI_OBSERVATION_STREAM_ENABLED=1
    exec "$PYTHON_BIN" -m app.runtime_cohort apply-plan "$@"
    ;;
  cohort-market-plan|cohort-market-apply|cohort-market-forward)
    shift
    export GUIYI_RUNTIME_HANDOVER_ENABLED=1 GUIYI_OBSERVATION_STREAM_ENABLED=1
    exec "$PYTHON_BIN" -m app.runtime_market_macos "$SERVICE" "$@"
    ;;
  cohort-resolve)
    shift
    export GUIYI_RUNTIME_HANDOVER_ENABLED=1 GUIYI_OBSERVATION_STREAM_ENABLED=1
    exec "$PYTHON_BIN" -m app.runtime_cohort resolve-restored "$@"
    ;;
  handover-candidate)
    exec "$PYTHON_BIN" -m app.runtime_deployment candidate "${2:?}" "${3:?}" "${4:?}"
    ;;
  market-feed)
    [[ -x "$PYTHON_BIN" ]] || exit 78
    exec "$PYTHON_BIN" -m app.runtime_entry market-feed
    ;;
  api)
    [[ -x "$PYTHON_BIN" ]] || { printf '[run-local-service] runtime python unavailable: %s\n' "$PYTHON_BIN" >&2; exit 78; }
    # Newow snapshot tokens, deduplication and heavy admission share one process.
    # Keep this explicit: WEB_CONCURRENCY must not create independent owners.
    if [[ "${GUIYI_RUNTIME_HANDOVER_ENABLED:-0}" == "1" ]]; then
      exec "$PYTHON_BIN" -m app.runtime_deployment port-service api
    fi
    exec "$PYTHON_BIN" -m uvicorn app.main:app --app-dir "$PROJECT_ROOT/services/quant-api" --host 127.0.0.1 --port 8000 --workers 1 --no-access-log
    ;;
  live)
    [[ -x "$PYTHON_BIN" ]] || { printf '[run-local-service] runtime python unavailable: %s\n' "$PYTHON_BIN" >&2; exit 78; }
    exec "$PYTHON_BIN" -m app.runtime_entry live
    ;;
  alert)
    [[ -x "$PYTHON_BIN" ]] || { printf '[run-local-service] runtime python unavailable: %s\n' "$PYTHON_BIN" >&2; exit 78; }
    exec "$PYTHON_BIN" -m app.runtime_entry alert
    ;;
  home-projection)
    [[ -x "$PYTHON_BIN" ]] || exit 78
    exec "$PYTHON_BIN" -m app.runtime_entry home-projection
    ;;
  reference-worker)
    [[ -x "$PYTHON_BIN" ]] || { printf '[run-local-service] runtime python unavailable\n' >&2; exit 78; }
    exec "$PYTHON_BIN" -m app.reference_trading.worker_entry
    ;;
  after-market)
    [[ -x "$PYTHON_BIN" ]] || { printf '[run-local-service] runtime python unavailable: %s\n' "$PYTHON_BIN" >&2; exit 78; }
    exec "$PYTHON_BIN" -m app.runtime_entry after-market
    ;;
  late-provider-recovery)
    [[ -x "$PYTHON_BIN" ]] || exit 78
    exec "$PYTHON_BIN" -m app.runtime_entry late-provider-recovery
    ;;
  weekly-audit)
    [[ -x "$PYTHON_BIN" ]] || { printf '[run-local-service] runtime python unavailable\n' >&2; exit 78; }
    exec "$PYTHON_BIN" -m app.runtime_entry weekly-audit
    ;;
  weekly-audit-scheduled)
    [[ -x "$PYTHON_BIN" ]] || { printf '[run-local-service] runtime python unavailable\n' >&2; exit 78; }
    exec "$PYTHON_BIN" -m app.runtime_entry weekly-audit-scheduled
    ;;
  web)
    [[ -f "$PROJECT_ROOT/apps/quant-web/dist/index.html" ]] || { printf '[run-local-service] frontend dist missing; run pnpm --dir apps/quant-web build\n' >&2; exit 2; }
    [[ -f "$PROJECT_ROOT/apps/quant-web/node_modules/vite/bin/vite.js" ]] || { printf '[run-local-service] frontend vite entrypoint missing; run pnpm --dir apps/quant-web install\n' >&2; exit 2; }
    if [[ "${GUIYI_RUNTIME_HANDOVER_ENABLED:-0}" == "1" ]]; then
      exec "$PYTHON_BIN" -m app.runtime_deployment port-service web
    fi
    exec node "$PROJECT_ROOT/apps/quant-web/node_modules/vite/bin/vite.js" preview "$PROJECT_ROOT/apps/quant-web" --host 127.0.0.1 --port 5173 --strictPort
    ;;
  *)
    printf '[run-local-service] unknown service: %s\n' "$SERVICE" >&2
    exit 2
    ;;
esac
