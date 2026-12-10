#!/usr/bin/env bash
set -euo pipefail

LOG_DIR="${GUIYI_LOG_DIR:-$HOME/Library/Logs/GuiyiQuant}"
MAX_BYTES="${GUIYI_LOG_MAX_BYTES:-10485760}"
KEEP="${GUIYI_LOG_KEEP:-5}"

[[ "$MAX_BYTES" =~ ^[1-9][0-9]*$ ]] || { printf '[rotate-logs] invalid GUIYI_LOG_MAX_BYTES\n' >&2; exit 2; }
[[ "$KEEP" =~ ^[1-9][0-9]*$ ]] || { printf '[rotate-logs] invalid GUIYI_LOG_KEEP\n' >&2; exit 2; }
log_files=("$LOG_DIR"/*.log)
if [[ -z "${GUIYI_LOG_DIR:-}" ]]; then
  for service in market-feed live after-market late-provider-recovery weekly-audit log-rotate; do
    log_files+=("$HOME/Library/Logs/guiyi-$service.launchd.log")
  done
fi

for log_file in "${log_files[@]}"; do
  [[ -f "$log_file" && ! -L "$log_file" ]] || continue
  read -r size links < <(stat -f '%z %l' "$log_file") || continue
  [[ "$links" == 1 ]] || continue
  (( size >= MAX_BYTES )) || continue
  rm -f "$log_file.$KEEP"
  for ((index=KEEP-1; index>=1; index--)); do
    [[ -f "$log_file.$index" ]] && mv "$log_file.$index" "$log_file.$((index + 1))"
  done
  cp "$log_file" "$log_file.1"
  : >"$log_file"
done
