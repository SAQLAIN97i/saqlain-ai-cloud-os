#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ ! -f .env ]]; then
  echo "Missing .env. Run bash .devcontainer/setup.sh first."
  exit 1
fi
docker compose --profile agent-worker up -d --build api agent-worker
telegram_token="$(sed -n 's/^TELEGRAM_BOT_TOKEN=//p' .env | tail -n 1)"
telegram_users="$(sed -n 's/^TELEGRAM_ALLOWED_USER_IDS=//p' .env | tail -n 1)"
if [[ "$telegram_token" =~ ^[0-9]+:[A-Za-z0-9_-]{20,}$ ]] && [[ "$telegram_users" =~ ^[0-9]+(,[0-9]+)*$ ]]; then
  python3 - <<'PY'
from pathlib import Path
p = Path(".env")
lines = p.read_text(encoding="utf-8").splitlines()
for i, line in enumerate(lines):
    if line.startswith("TELEGRAM_MAUSBOT_ENABLED="):
        lines[i] = "TELEGRAM_MAUSBOT_ENABLED=1"
        break
else:
    lines.append("TELEGRAM_MAUSBOT_ENABLED=1")
p.write_text("\n".join(lines) + "\n", encoding="utf-8")
p.chmod(0o600)
PY
  docker compose up -d telegram
  echo "MausBot API, unified worker and Telegram webhook service are running."
else
  echo "MausBot API and worker are running. Telegram awaits a real bot token and numeric allowlist."
fi
docker compose ps
