#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ ! -f .env ]]; then cp .env.example .env; fi
python3 - <<'PY'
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
    api_token = secrets.token_urlsafe(48)
set_value("SAQLAIN_API_TOKEN", api_token)
webhook_secret = values.get("TELEGRAM_WEBHOOK_SECRET", "")
if not webhook_secret or webhook_secret.startswith("replace_with_"):
    webhook_secret = secrets.token_urlsafe(32)
set_value("TELEGRAM_WEBHOOK_SECRET", webhook_secret)
actor_id = values.get("SAQLAIN_ACTOR_ID", "")
if not actor_id or actor_id.startswith("replace_with_"):
    set_value("SAQLAIN_ACTOR_ID", "user:owner")
for key in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_ALLOWED_USER_IDS"):
    supplied = os.environ.get(key, "").strip()
    if supplied:
        set_value(key, supplied)
path.write_text("\n".join(lines) + "\n", encoding="utf-8")
path.chmod(0o600)
print("MausBot runtime .env prepared. Generated secrets were not printed.")
PY
mkdir -p workspaces/default
