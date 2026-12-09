#!/usr/bin/env bash
set -euo pipefail

mkdir -p workspaces/default
find workspaces -type d -exec chmod 0777 {} + 2>/dev/null || true
find workspaces -type f -exec chmod 0666 {} + 2>/dev/null || true
cd "$(dirname "$0")/.."
if [[ ! -f .env ]]; then
  echo "Missing .env. Run bash .devcontainer/setup.sh first."
  exit 1
fi

if [[ -n "${CODESPACE_NAME:-}" && -n "${GITHUB_CODESPACES_PORT_FORWARDING_DOMAIN:-}" ]]; then
  python3 - <<'PY'
from pathlib import Path
import os
p = Path(".env")
lines = p.read_text(encoding="utf-8").splitlines()
domain = f"{os.environ['CODESPACE_NAME']}-8001.{os.environ['GITHUB_CODESPACES_PORT_FORWARDING_DOMAIN']}"
for i, line in enumerate(lines):
    if line.startswith("DOMAIN="):
        lines[i] = "DOMAIN=" + domain
        break
else:
    lines.append("DOMAIN=" + domain)
p.write_text("\n".join(lines) + "\n", encoding="utf-8")
p.chmod(0o600)
PY
fi

read_flag() {
  local key="$1"
  awk -F= -v key="$key" '
    $1 == key { value=tolower($2) }
    END {
      if (value=="1" || value=="true" || value=="yes" || value=="on") print "yes"
      else print "no"
    }
  ' .env
}

local_model_enabled="$(read_flag SAQLAIN_LOCAL_MODEL_ENABLED)"
hermes_enabled="$(read_flag MAUSBOT_HERMES_ENABLED)"
openclaw_enabled="$(read_flag MAUSBOT_OPENCLAW_ENABLED)"
opencode_enabled="$(read_flag MAUSBOT_OPENCODE_ENABLED)"
aider_enabled="$(read_flag MAUSBOT_AIDER_ENABLED)"
other_agents_enabled="$(awk -F= '
  /^MAUSBOT_(OPENHANDS|MCP_AGENT)_ENABLED=/ {
    value=tolower($2)
    if (value=="1" || value=="true" || value=="yes" || value=="on") found=1
  }
  END { if (found) print "yes"; else print "no" }
' .env)"

if [[ "$other_agents_enabled" == "yes" ]]; then
  docker compose --profile agent-worker stop agent-worker >/dev/null 2>&1 || true
  echo "Unsupported agent flags are enabled. This Codespaces image includes Aider, OpenCode, Hermes and OpenClaw; disable OpenHands and MCP_AGENT until their runtimes are installed."
  exit 1
fi
if [[ "$local_model_enabled" != "yes" ]] && { [[ "$hermes_enabled" == "yes" ]] || [[ "$openclaw_enabled" == "yes" ]] || [[ "$opencode_enabled" == "yes" ]] || [[ "$aider_enabled" == "yes" ]]; }; then
  docker compose --profile agent-worker stop agent-worker >/dev/null 2>&1 || true
  echo "An agent runtime is enabled but SAQLAIN_LOCAL_MODEL_ENABLED is off. Enable the local model or disable Aider, OpenCode, Hermes and OpenClaw."
  exit 1
fi

if [[ "$local_model_enabled" == "yes" ]]; then
  echo "Starting the local Qwen3-4B model. First launch downloads about 2.5 GB."
  docker compose --profile local-model up -d llama
  python3 - <<'PY'
import time
import urllib.request

opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
for attempt in range(240):
    try:
        with opener.open("http://127.0.0.1:8080/health", timeout=3) as response:
            if response.status == 200:
                print("Local Qwen model is ready.")
                break
    except Exception:
        pass
    time.sleep(5)
else:
    raise SystemExit("Local model did not become ready within 20 minutes. Inspect: docker compose --profile local-model logs --tail=100 llama")
PY
else
  docker compose --profile local-model stop llama >/dev/null 2>&1 || true
fi

# MausBot Core starts after the optional local model is ready, so the model
# registry never advertises an endpoint that is still downloading its weights.
docker compose up -d --build api

if [[ "$hermes_enabled" == "yes" || "$openclaw_enabled" == "yes" || "$opencode_enabled" == "yes" || "$aider_enabled" == "yes" ]]; then
  # Codespaces disks are finite and repeated Docker builds can exhaust them.
  # Reclaim only stale BuildKit cache and dangling images when free space is low;
  # never prune named volumes, which contain user data and model downloads.
  available_kb="$(df -Pk / | awk 'NR == 2 { print $4 }')"
  if [[ "$available_kb" =~ ^[0-9]+$ ]] && (( available_kb < 6291456 )); then
    echo "Low disk space detected ($(awk -v kb="$available_kb" 'BEGIN { printf "%.1f GiB", kb/1048576 }') free). Cleaning stale Docker build cache..."
    docker builder prune -af --filter until=24h || true
    docker image prune -f || true
    available_kb="$(df -Pk / | awk 'NR == 2 { print $4 }')"
    if [[ "$available_kb" =~ ^[0-9]+$ ]] && (( available_kb < 2097152 )); then
      echo "Less than 2 GiB remains after safe cleanup; skipping worker image build to avoid exhausting the Codespace disk." >&2
      docker system df || true
      exit 1
    fi
  fi
  # Keep BuildKit cache enabled: --no-cache needlessly duplicates large layers
  # and defeats the persistent Hermes package cache.
  docker compose --profile agent-worker --profile local-model build agent-worker
  docker compose --profile agent-worker --profile local-model up -d agent-worker
  worker_container="$(docker compose --profile agent-worker --profile local-model ps -q agent-worker)"
  if [[ -z "$worker_container" ]]; then
    echo "MausBot agent worker container was not created."
    exit 1
  fi
  worker_ready=no
  for _ in $(seq 1 600); do
    if ! worker_health="$(docker inspect --format '{{.State.Health.Status}}' "$worker_container" 2>/dev/null)"; then
      worker_health=missing
    fi
    if [[ "$worker_health" == "healthy" ]]; then
      worker_ready=yes
      break
    fi
    if [[ "$worker_health" == "unhealthy" || "$worker_health" == "missing" ]]; then
      break
    fi
    sleep 2
  done
  if [[ "$worker_ready" != "yes" ]]; then
    docker compose --profile agent-worker --profile local-model logs --tail 80 agent-worker || true
    echo "MausBot agent worker did not become healthy within 20 minutes."
    exit 1
  fi
  echo "MausBot agent worker is healthy."
  echo "MausBot Core, local Qwen3-4B, Aider and configured agent worker services are running together."
else
  docker compose --profile agent-worker stop agent-worker >/dev/null 2>&1 || true
  echo "MausBot Core is running. Aider, OpenCode, Hermes and OpenClaw are disabled."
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
  configured_domain="$(sed -n 's/^DOMAIN=//p' .env | tail -n 1)"
  if [[ -n "$configured_domain" && "$configured_domain" != "example.com" ]]; then
    if docker compose exec -T telegram python -m src.telegram.register_webhook; then
      echo "Telegram webhook is registered and owner allowlisting is active."
    else
      echo "Telegram service is running, but webhook registration failed. Check DOMAIN, port 8001 visibility, bot token and webhook secret."
    fi
  else
    echo "Telegram service is running, but DOMAIN is not configured. Set it to the public HTTPS hostname for port 8001."
  fi
else
  docker compose stop telegram >/dev/null 2>&1 || true
  echo "Telegram awaits a real bot token and numeric allowlist."
fi

docker compose ps
