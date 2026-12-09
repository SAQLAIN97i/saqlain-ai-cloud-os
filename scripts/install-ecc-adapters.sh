#!/usr/bin/env bash
# Install the pinned ECC adapters into the worker's persistent agent homes.
set -euo pipefail
umask 077

enabled="${MAUSBOT_ECC_ENABLED:-1}"
case "$enabled" in 1|true|yes|on) ;; *) echo "ECC adapter installation is disabled."; exit 0 ;; esac

ref="${MAUSBOT_ECC_REF:-v2.2.0}"
if [[ ! "$ref" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
  echo "MAUSBOT_ECC_REF must be a version tag such as v2.2.0." >&2
  exit 1
fi

ecc_home="${MAUSBOT_ECC_HOME:-/app/.local/share/ecc-source}"
repo="https://github.com/affaan-m/ECC.git"
marker="$ecc_home/.mausbot-installed-$ref"

for command_name in git node npm hermes opencode; do
  command -v "$command_name" >/dev/null 2>&1 || {
    echo "ECC installation requires $command_name in the worker image." >&2
    exit 1
  }
done

if [[ -f "$marker" && "${MAUSBOT_ECC_FORCE:-0}" != "1" ]]; then
  echo "ECC $ref adapters already installed in persistent worker storage."
  exit 0
fi

mkdir -p "$(dirname "$ecc_home")"
if [[ -d "$ecc_home/.git" ]]; then
  git -C "$ecc_home" fetch --depth 1 origin "refs/tags/$ref:refs/tags/$ref"
else
  git clone --depth 1 --branch "$ref" "$repo" "$ecc_home"
fi
git -C "$ecc_home" checkout --detach "$ref"
cd "$ecc_home"

echo "Installing ECC's minimal Hermes adapter..."
./install.sh --profile minimal --target hermes

echo "Building and installing ECC's minimal OpenCode adapter..."
npm_config_cache=/tmp/npm-cache npm ci --no-audit --no-fund
npm run build:opencode
./install.sh --profile minimal --target opencode

printf '%s\n' "$ref" > "$marker"
chmod 0600 "$marker"
echo "ECC $ref Hermes and OpenCode adapters installed successfully."
echo "ECC does not configure provider credentials, model access, or full feature parity."
