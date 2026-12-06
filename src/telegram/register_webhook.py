"""Register and verify the public Telegram webhook using environment secrets.

Run inside the Telegram container after HTTPS ingress is live:
    python -m src.telegram.register_webhook
"""
from __future__ import annotations

import json
import os
import re
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

from src.telegram.config import load_config


_SECRET = re.compile(r"^[A-Za-z0-9_-]{1,256}$")
_TOKEN = re.compile(r"^[0-9]+:[A-Za-z0-9_-]{20,}$")
_HOST = re.compile(r"^(?=.{1,253}$)(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)(?:\\.(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?))*$")


def build_webhook_url(domain: str) -> str:
    if not isinstance(domain, str) or not domain.strip():
        raise ValueError("DOMAIN must be configured.")
    domain = domain.strip()
    if "://" in domain or any(char in domain for char in "/?#@"):
        raise ValueError("DOMAIN must contain only a DNS name and optional port.")
    parsed = urlsplit("https://" + domain)
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("DOMAIN has an invalid port.") from exc
    if (not parsed.netloc or parsed.path or parsed.query or parsed.fragment
            or parsed.username or parsed.password or port not in {None, 443}
            or not _HOST.fullmatch(parsed.hostname or "")):
        raise ValueError("DOMAIN must be a valid DNS hostname on HTTPS port 443.")
    return f"https://{parsed.netloc}/telegram/webhook"


def _request(bot_token: str, method: str, fields: dict | None = None, http_open=urlopen) -> dict:
    url = f"https://api.telegram.org/bot{bot_token}/{method}"
    data = urlencode(fields).encode("utf-8") if fields is not None else None
    request = Request(url, data=data, method="POST" if data is not None else "GET")
    if data is not None:
        request.add_header("Content-Type", "application/x-www-form-urlencoded")
    try:
        with http_open(request, timeout=20) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except Exception as exc:
        raise RuntimeError("Telegram Bot API request failed; check network access and bot credentials.") from exc
    if not isinstance(payload, dict) or payload.get("ok") is not True:
        raise RuntimeError("Telegram Bot API rejected the webhook request.")
    return payload.get("result")


def register_webhook(bot_token: str, webhook_secret: str, domain: str, http_open=urlopen) -> dict:
    if not isinstance(bot_token, str) or not _TOKEN.fullmatch(bot_token):
        raise ValueError("TELEGRAM_BOT_TOKEN is missing or has an invalid format.")
    if not isinstance(webhook_secret, str) or not _SECRET.fullmatch(webhook_secret):
        raise ValueError("TELEGRAM_WEBHOOK_SECRET must use 1-256 letters, digits, underscores or hyphens.")
    webhook_url = build_webhook_url(domain)
    _request(
        bot_token, "setWebhook",
        {
            "url": webhook_url,
            "secret_token": webhook_secret,
            "allowed_updates": json.dumps(["message"]),
            "drop_pending_updates": "false",
        },
        http_open=http_open,
    )
    info = _request(bot_token, "getWebhookInfo", http_open=http_open)
    if not isinstance(info, dict) or info.get("url") != webhook_url:
        raise RuntimeError("Telegram did not confirm the expected webhook URL.")
    return info


def main() -> int:
    try:
        config = load_config(os.environ)
        info = register_webhook(
            config.bot_token, config.webhook_secret,
            os.environ.get("DOMAIN", ""),
        )
    except Exception:
        print("Telegram webhook registration failed. Check DOMAIN, bot token, webhook secret and outbound network access.")
        return 1
    print(f"Telegram webhook is active: {info['url']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
