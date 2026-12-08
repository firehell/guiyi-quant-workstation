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
"${isolated_env[@]}" python3 -IB "$project/verify.py" prepare "$1"
mkdir "$venv"

# Disable caller configuration that could select another project, interpreter or index.
uv_bin="$(command -v uv)"
build_env=("${isolated_env[@]}" "UV_PROJECT_ENVIRONMENT=$venv")
for name in UV_CACHE_DIR HTTPS_PROXY HTTP_PROXY NO_PROXY https_proxy http_proxy no_proxy; do
    if [[ -n "${!name:-}" ]]; then
        build_env+=("$name=${!name}")
    fi
done
"${build_env[@]}" "$uv_bin" sync --locked --no-dev --no-build --no-python-downloads --link-mode copy \
    --python 3.13 --project "$project"
"${build_env[@]}" "$uv_bin" pip install --python "$venv/bin/python" --no-deps --only-binary vnpy --link-mode copy \
    --require-hashes -r "$project/headless-requirements.txt"
"${isolated_env[@]}" "$venv/bin/python" -IB "$project/verify.py" smoke "$1"
