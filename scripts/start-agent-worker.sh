#!/usr/bin/env bash
set -euo pipefail
umask 077

if [[ "${MAUSBOT_ECC_ENABLED:-1}" =~ ^(1|true|yes|on)$ ]]; then
  echo "Checking pinned ECC agent adapters..."
  bash /app/scripts/install-ecc-adapters.sh
fi

opencode_enabled=0
openclaw_enabled=0
aider_enabled=0
opencode_pid=""
gateway_pid=""

if [[ "${MAUSBOT_AIDER_ENABLED:-0}" =~ ^(1|true|yes|on)$ ]]; then
  aider_enabled=1
  : "${MAUSBOT_AIDER_WORKSPACE_DIR:?Aider workspace directory is required}"
  command -v aider >/dev/null 2>&1 || {
    echo "Aider is enabled but its pinned CLI is missing from the worker image."
    exit 1
  }
  aider --version
  mkdir -p "$MAUSBOT_AIDER_WORKSPACE_DIR"
  if ! git -C "$MAUSBOT_AIDER_WORKSPACE_DIR" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
    git -C "$MAUSBOT_AIDER_WORKSPACE_DIR" init -q
  fi
  echo "Aider is ready with a persistent Git-backed workspace and the configured local model."
fi

if [[ "${MAUSBOT_OPENCODE_ENABLED:-0}" =~ ^(1|true|yes|on)$ ]]; then
  opencode_enabled=1
  : "${MAUSBOT_OPENCODE_PASSWORD:?MAUSBOT_OPENCODE_PASSWORD is required when OpenCode is enabled}"
  : "${MAUSBOT_OPENCODE_MODEL_JSON:?MAUSBOT_OPENCODE_MODEL_JSON is required when OpenCode is enabled}"
  : "${MAUSBOT_OPENCODE_WORKSPACE_DIR:?OpenCode workspace directory is required}"
  mkdir -p /app/.config/opencode /app/.local/share/opencode

  # Manage one explicit OpenAI-compatible local model; never let OpenCode
  # discover hosted providers in this no-API-key profile.
  python3 - <<'PY'
import json
import os
from pathlib import Path

model_config = json.loads(os.environ["MAUSBOT_OPENCODE_MODEL_JSON"])
provider_id = model_config.get("providerID")
model_id = model_config.get("modelID")
expected_model = os.environ.get("MAUSBOT_HERMES_MODEL", "Qwen/Qwen3-4B-GGUF:Q4_K_M")
if provider_id != "llamacpp" or model_id != expected_model:
    raise SystemExit("OpenCode model must match the configured local llama.cpp model.")

config = {
    "$schema": "https://opencode.ai/config.json",
    "model": f"{provider_id}/{model_id}",
    "providers": {
        provider_id: {
            "name": "llama.cpp (private local model)",
            "package": "@opencode/ai/providers/openai-compatible",
            "settings": {
                "baseURL": os.environ.get("MAUSBOT_HERMES_BASE_URL", "http://llama:8080/v1"),
            },
            "models": {
                model_id: {
                    "name": "Qwen3-4B local",
                    "modelID": model_id,
                    "capabilities": {
                        "tools": True,
                        "input": ["text"],
                        "output": ["text"],
                    },
                    "limit": {"context": 4096, "output": 1024},
                }
            },
        }
    },
}
path = Path.home() / ".config" / "opencode" / "opencode.json"
path.parent.mkdir(parents=True, exist_ok=True)
if path.exists():
    try:
        existing = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SystemExit("Existing OpenCode config is invalid; refusing to overwrite it.") from exc
    if not isinstance(existing, dict):
        raise SystemExit("Existing OpenCode config must be a JSON object; refusing to overwrite it.")
    merged = dict(existing)
    for key, value in config.items():
        if key == "providers" and isinstance(merged.get(key), dict):
            merged[key] = {**merged[key], **value}
        else:
            merged[key] = value
    config = merged
path.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
path.chmod(0o600)
PY

  (umask 000; OPENCODE_PASSWORD="$MAUSBOT_OPENCODE_PASSWORD" opencode serve \
    --hostname 127.0.0.1 --port 4096) >/tmp/opencode-server.log 2>&1 &
  opencode_pid=$!
  python3 - <<'PY'
import base64
import os
import time
import urllib.request

password = os.environ["MAUSBOT_OPENCODE_PASSWORD"]
basic = base64.b64encode(("opencode:" + password).encode()).decode()
request = urllib.request.Request(
    "http://127.0.0.1:4096/api/info",
    headers={"Authorization": "Basic " + basic},
)
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
for _ in range(60):
    try:
        with opener.open(request, timeout=3) as response:
            if response.status == 200:
                print("OpenCode server is ready on its private loopback listener.")
                break
    except Exception:
        pass
    time.sleep(2)
else:
    raise SystemExit("OpenCode server did not become ready; inspect /tmp/opencode-server.log.")
PY
  if ! kill -0 "$opencode_pid" 2>/dev/null; then
    echo "OpenCode server exited during startup."
    exit 1
  fi
fi

if [[ "${MAUSBOT_OPENCLAW_ENABLED:-0}" =~ ^(1|true|yes|on)$ ]]; then
  openclaw_enabled=1
  : "${MAUSBOT_OPENCLAW_API_TOKEN:?MAUSBOT_OPENCLAW_API_TOKEN is required when OpenClaw is enabled}"
  : "${MAUSBOT_OPENCLAW_WORKSPACE_DIR:?OpenClaw workspace directory is required}"
  export OPENCLAW_STATE_DIR="${OPENCLAW_STATE_DIR:-/app/.openclaw}"
  export OPENCLAW_CONFIG_PATH="${OPENCLAW_CONFIG_PATH:-/app/.openclaw/openclaw.json}"
  mkdir -p "$OPENCLAW_STATE_DIR"

  if [[ ! -s "$OPENCLAW_CONFIG_PATH" ]]; then
    openclaw onboard --non-interactive --mode local \
      --auth-choice custom-api-key \
      --custom-base-url "${MAUSBOT_HERMES_BASE_URL:-http://llama:8080/v1}" \
      --custom-model-id "${MAUSBOT_HERMES_MODEL:-Qwen/Qwen3-4B-GGUF:Q4_K_M}" \
      --custom-provider-id llama-cpp \
      --custom-compatibility openai \
      --custom-text-input \
      --accept-risk \
      --skip-health >/dev/null
  fi

  # Gateway is loopback-only and never published as a container port.
  openclaw config set gateway.mode local
  openclaw config set gateway.port 18789
  openclaw config set gateway.bind loopback
  openclaw config set gateway.auth.token "$MAUSBOT_OPENCLAW_API_TOKEN" >/dev/null
  openclaw config set gateway.auth.mode token
  openclaw config set gateway.http.endpoints.chatCompletions.enabled true
  openclaw config set agents.defaults.workspace "$MAUSBOT_OPENCLAW_WORKSPACE_DIR"

  (umask 000; openclaw gateway --port 18789) >/tmp/openclaw-gateway.log 2>&1 &
  gateway_pid=$!
  python3 - <<'PY'
import os
import time
import urllib.request

token = os.environ["MAUSBOT_OPENCLAW_API_TOKEN"]
request = urllib.request.Request(
    "http://127.0.0.1:18789/v1/models",
    headers={"Authorization": "Bearer " + token},
)
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
for _ in range(60):
    try:
        with opener.open(request, timeout=3) as response:
            if response.status == 200:
                print("OpenClaw Gateway is ready on its private loopback listener.")
                break
    except Exception:
        pass
    time.sleep(2)
else:
    raise SystemExit("OpenClaw Gateway did not become ready; inspect /tmp/openclaw-gateway.log.")
PY
  if ! kill -0 "$gateway_pid" 2>/dev/null; then
    echo "OpenClaw Gateway exited during startup."
    exit 1
  fi
fi

rm -f /tmp/agent-worker-ready
worker_pid=""
cleanup() {
  if [[ -n "$worker_pid" ]]; then
    kill -TERM "$worker_pid" 2>/dev/null || true
  fi
  if [[ -n "$gateway_pid" ]]; then
    kill -TERM "$gateway_pid" 2>/dev/null || true
  fi
  if [[ -n "$opencode_pid" ]]; then
    kill -TERM "$opencode_pid" 2>/dev/null || true
  fi
}
trap cleanup EXIT INT TERM

(umask 000; python -m src.jobs.worker_service) &
worker_pid=$!
sleep 2
if ! kill -0 "$worker_pid" 2>/dev/null; then
  echo "MausBot worker exited during startup."
  wait "$worker_pid" 2>/dev/null || true
  exit 1
fi
touch /tmp/agent-worker-ready

while kill -0 "$worker_pid" 2>/dev/null; do
  if [[ "$openclaw_enabled" == "1" ]] && ! kill -0 "$gateway_pid" 2>/dev/null; then
    echo "OpenClaw Gateway stopped unexpectedly; stopping the worker for a clean restart."
    kill -TERM "$worker_pid" 2>/dev/null || true
    wait "$worker_pid" 2>/dev/null || true
    exit 1
  fi
  if [[ "$opencode_enabled" == "1" ]] && ! kill -0 "$opencode_pid" 2>/dev/null; then
    echo "OpenCode server stopped unexpectedly; stopping the worker for a clean restart."
    kill -TERM "$worker_pid" 2>/dev/null || true
    wait "$worker_pid" 2>/dev/null || true
    exit 1
  fi
  sleep 5
done

wait "$worker_pid"
