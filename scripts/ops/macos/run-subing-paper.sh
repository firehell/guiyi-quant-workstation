#!/bin/bash
set -euo pipefail
readonly paper_root="${1:?PAPER_SOURCE_ROOT_REQUIRED}"
shift
[[ "$paper_root" == /Volumes/* && -d "$paper_root" && ! -L "$paper_root" ]] || exit 64
exec /usr/bin/env -i HOME="$HOME" USER="$USER" LOGNAME="$LOGNAME" \
 PATH='/usr/bin:/bin:/usr/sbin:/sbin' \
 PYTHONPATH="$paper_root:$paper_root/services/quant-api:$paper_root/packages/quant-core" \
 /bin/bash -euo pipefail -c '
  cd "$1"
  shift
  umask 077
  worker_args=(--start 16 --refresh-facts)
  if [[ "${1-}" == --formal-tick ]]; then
    worker_args+=(--formal-tick)
    shift
  fi
  [[ "$#" -le 1 ]] || exit 64
  if [[ "$#" -eq 1 ]]; then
    [[ "$1" == /* ]] || exit 64
    worker_args+=(--restart-from-proof "$1")
  fi
  exec "$PWD/services/quant-api/.venv/bin/python" -m app.subing_portfolio_worker "${worker_args[@]}"
 ' bash "$paper_root" "$@"
