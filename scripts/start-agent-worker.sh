#!/usr/bin/env bash
set -euo pipefail

if [[ "${MAUSBOT_OPENCLAW_ENABLED:-0}" =~ ^(1|true|yes|on)$ ]]; then
  : "${MAUSBOT_OPENCLAW_TOKEN:?MAUSBOT_OPENCLAW_TOKEN is required when OpenClaw is enabled}"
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
      --skip-health
  fi

  # Keep the Gateway private to this worker container. The token is generated
  # in the ignored .env and is never published as a container port.
  openclaw config set gateway.mode local
  openclaw config set gateway.port 18789
  openclaw config set gateway.bind loopback
  openclaw config set gateway.auth.mode token
  openclaw config set gateway.auth.token "$MAUSBOT_OPENCLAW_TOKEN"
  openclaw config set gateway.http.endpoints.chatCompletions.enabled true
  openclaw config set gateway.resources.profile lean
  openclaw config set agents.defaults.workspace "$MAUSBOT_OPENCLAW_WORKSPACE_DIR"

  openclaw gateway --port 18789 >/tmp/openclaw-gateway.log 2>&1 &
  gateway_pid=$!
  python3 - <<'PY'
import os
import time
import urllib.request

token = os.environ["MAUSBOT_OPENCLAW_TOKEN"]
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
    raise SystemExit("OpenClaw Gateway did not become ready; inspect its container logs.")
PY
  if ! kill -0 "$gateway_pid" 2>/dev/null; then
    echo "OpenClaw Gateway exited during startup."
    exit 1
  fi
fi

exec python -m src.jobs.worker_service
