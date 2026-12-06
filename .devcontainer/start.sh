#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ ! -f .env ]]; then
  echo "Missing .env. Run bash .devcontainer/setup.sh first."
  exit 1
fi

# MausBot Core always starts. The worker is started only when at least one
# specialist is explicitly enabled; an empty worker cannot execute tasks.
docker compose up -d --build api

agent_enabled="$(awk -F= '
  /^MAUSBOT_(OPENCODE|HERMES|AIDER|OPENCLAW|OPENHANDS|MCP_AGENT)_ENABLED=/ {
    value=tolower($2)
    if (value=="1" || value=="true" || value=="yes" || value=="on") found=1
  }
  END { if (found) print "yes"; else print "no" }
' .env)"
if [[ "$agent_enabled" == "yes" ]]; then
  docker compose --profile agent-worker up -d --build agent-worker
  echo "MausBot Core and the configured unified agent worker are running together."
else
  echo "MausBot Core is running. The unified worker will start after a reviewed agent is enabled and its runtime is installed."
fi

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
  echo "Telegram webhook service is running."
else
  echo "Telegram awaits a real bot token and numeric allowlist."
fi

docker compose ps
