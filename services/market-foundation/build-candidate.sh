#!/usr/bin/env bash
# Build in a clean, inactive checkout at an explicitly selected commit.
set -euo pipefail

[[ "$#" == 1 && "$1" =~ ^[0-9a-f]{40}$ ]] || {
    printf '%s\n' 'Usage: bash services/market-foundation/build-candidate.sh FULL_COMMIT_SHA' >&2
    exit 64
}
root="$(cd -P "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
project="$root/services/market-foundation"
venv="$project/.venv"

isolated_env=(/usr/bin/env -i "HOME=$HOME" "PATH=/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin")
cache_dir="$("${isolated_env[@]}" python3 -IB "$project/verify.py" prepare "$1" "${UV_CACHE_DIR:-}")"
mkdir "$venv"

# Disable caller configuration that could select another project, interpreter or index.
uv_bin="$(command -v uv)"
build_env=("${isolated_env[@]}" "UV_PROJECT_ENVIRONMENT=$venv" "UV_CACHE_DIR=$cache_dir")
for name in HTTPS_PROXY HTTP_PROXY NO_PROXY https_proxy http_proxy no_proxy; do
    if [[ -n "${!name:-}" ]]; then
        build_env+=("$name=${!name}")
    fi
done
"${build_env[@]}" "$uv_bin" --no-config sync --locked --no-dev --no-build --no-python-downloads --link-mode copy \
    --python 3.13 --project "$project"
wheel_root="$venv/market-artifacts"
"${build_env[@]}" SOURCE_DATE_EPOCH=1704067200 "$uv_bin" --no-config build --wheel --no-sources \
    --python "$venv/bin/python" --out-dir "$wheel_root" "$root/packages/quant-core"
core_requirement="$("${isolated_env[@]}" "$venv/bin/python" -IB "$project/verify.py" core "$1")"
"${build_env[@]}" "$uv_bin" --no-config pip install --python "$venv/bin/python" --no-deps --only-binary vnpy --link-mode copy \
    --require-hashes -r "$project/headless-requirements.txt" -r - <<< "$core_requirement"
proof="$("${isolated_env[@]}" "$venv/bin/python" -IB "$project/verify.py" smoke "$1")"
printf '%s\n' "$proof" > "$wheel_root/build.json"
printf '%s\n' "$proof"
