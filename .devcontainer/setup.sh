#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

created_env=0
if [[ ! -f .env ]]; then
  cp .env.example .env
  created_env=1
fi

MAUSBOT_CODESPACES_FRESH_ENV="$created_env" python3 - <<'PY'
from pathlib import Path
import os
import secrets

path = Path(".env")
lines = path.read_text(encoding="utf-8").splitlines()
values = {}
for line in lines:
    if not line or line.lstrip().startswith("#") or "=" not in line:
        continue
    key, value = line.split("=", 1)
    values[key] = value

def set_value(key: str, value: str) -> None:
    prefix = key + "="
    for index, line in enumerate(lines):
        if line.startswith(prefix):
            lines[index] = prefix + value
            return
    lines.append(prefix + value)

api_token = values.get("SAQLAIN_API_TOKEN", "")
if not api_token or api_token.startswith("replace_with_"):
    set_value("SAQLAIN_API_TOKEN", secrets.token_urlsafe(48))

webhook_secret = values.get("TELEGRAM_WEBHOOK_SECRET", "")
if not webhook_secret or webhook_secret.startswith("replace_with_"):
    set_value("TELEGRAM_WEBHOOK_SECRET", secrets.token_urlsafe(32))

actor_id = values.get("SAQLAIN_ACTOR_ID", "")
if not actor_id or actor_id.startswith("replace_with_"):
    set_value("SAQLAIN_ACTOR_ID", "user:owner")

codespace_name = os.environ.get("CODESPACE_NAME", "").strip()
forward_domain = os.environ.get("GITHUB_CODESPACES_PORT_FORWARDING_DOMAIN", "").strip()
if codespace_name and forward_domain:
    set_value("DOMAIN", f"{codespace_name}-8001.{forward_domain}")

for key in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_ALLOWED_USER_IDS"):
    supplied = os.environ.get(key, "").strip()
    if supplied:
        set_value(key, supplied)

# New Codespaces start with a no-hosted-key local model and bundled Aider/OpenCode/Hermes/OpenClaw agents.
# Existing .env choices are preserved on normal stop/start and rebuilds.
if os.environ.get("MAUSBOT_CODESPACES_FRESH_ENV") == "1":
    defaults = {
        "SAQLAIN_LOCAL_MODEL_ENABLED": "1",
        "SAQLAIN_LOCAL_MODEL_ID": "qwen3-4b-local",
        "SAQLAIN_LOCAL_MODEL_NAME": "Qwen/Qwen3-4B-GGUF:Q4_K_M",
        "SAQLAIN_LOCAL_MODEL_ENDPOINT": "http://llama:8080/v1",
        "SAQLAIN_WORKER_IMAGE": "saqlain-ai-cloud-os:agents",
        "MAUSBOT_AIDER_ENABLED": "1",
        "MAUSBOT_AIDER_WORKSPACE_DIR": "/workspaces/default",
        "MAUSBOT_AIDER_MODEL": "Qwen/Qwen3-4B-GGUF:Q4_K_M",
        "MAUSBOT_AIDER_BASE_URL": "http://llama:8080/v1",
        "MAUSBOT_AIDER_API_KEY": "local",
        "MAUSBOT_AIDER_TIMEOUT_SECONDS": "1800",
        "MAUSBOT_HERMES_ENABLED": "1",
        "MAUSBOT_HERMES_WORKSPACE_DIR": "/workspaces/default",
        "MAUSBOT_HERMES_MODEL": "Qwen/Qwen3-4B-GGUF:Q4_K_M",
        "MAUSBOT_HERMES_PROVIDER": "custom",
        "MAUSBOT_HERMES_BASE_URL": "http://llama:8080/v1",
        "MAUSBOT_HERMES_API_KEY": "EMPTY",
        "MAUSBOT_HERMES_TIMEOUT_SECONDS": "3600",
        "MAUSBOT_OPENCLAW_ENABLED": "1",
        "MAUSBOT_OPENCLAW_TIMEOUT_SECONDS": "3600",
        "MAUSBOT_OPENCODE_ENABLED": "1",
        "MAUSBOT_ECC_ENABLED": "1",
        "MAUSBOT_ECC_REF": "v2.2.0",
        "MAUSBOT_OPENCODE_BASE_URL": "http://127.0.0.1:4096",
        "MAUSBOT_OPENCODE_WORKSPACE_DIR": "/workspaces/default",
        "MAUSBOT_OPENCODE_AGENT": "build",
        "MAUSBOT_OPENCODE_MODEL_JSON": '{"providerID":"llamacpp","modelID":"Qwen/Qwen3-4B-GGUF:Q4_K_M"}',
        "MAUSBOT_OPENCODE_LOCAL_PROVIDER_IDS": "ollama,lmstudio,vllm,llamacpp",
        "MAUSBOT_OPENCODE_TIMEOUT_SECONDS": "3600",
        "MAUSBOT_OPENCLAW_BASE_URL": "http://127.0.0.1:18789/v1",
        "MAUSBOT_OPENCLAW_AGENT_ID": "main",
        "MAUSBOT_OPENCLAW_MODEL": "openclaw/default",
        "MAUSBOT_OPENCLAW_WORKSPACE_DIR": "/workspaces/default",
    }
    for key, value in defaults.items():
        set_value(key, value)

openclaw_token = values.get("MAUSBOT_OPENCLAW_API_TOKEN", "")
if not openclaw_token or openclaw_token.startswith("replace_with_"):
    set_value("MAUSBOT_OPENCLAW_API_TOKEN", secrets.token_urlsafe(32))

opencode_password = values.get("MAUSBOT_OPENCODE_PASSWORD", "")
if not opencode_password or opencode_password.startswith("replace_with_"):
    set_value("MAUSBOT_OPENCODE_PASSWORD", secrets.token_urlsafe(32))

path.write_text("\n".join(lines) + "\n", encoding="utf-8")
path.chmod(0o600)
print("MausBot runtime .env prepared. Generated secrets were not printed.")
PY

mkdir -p workspaces/default
chmod 0777 workspaces workspaces/default
