"""Minimal standard-library Telegram webhook adapter.

A deployment-specific HTTP entrypoint should pass the request headers and raw
body to process_webhook(). This module does not start a server or assume a
particular cloud runtime.
"""
from __future__ import annotations

import hmac
import json
from typing import Any, Dict, Set, Tuple
from urllib.request import Request, urlopen

from .handler import handle_update


def process_webhook(
    headers: Dict[str, str],
    body: bytes,
    *,
    bot_token: str,
    webhook_secret: str,
    allowed_user_ids: Set[int],
    http_open=urlopen,
) -> Tuple[int, Dict[str, Any]]:
    """Validate Telegram's webhook secret and send an authorized reply."""
    supplied_secret = headers.get("X-Telegram-Bot-Api-Secret-Token", "")
    if not webhook_secret or not hmac.compare_digest(
        supplied_secret, webhook_secret
    ):
        return 401, {"ok": False, "error": "unauthorized"}

    if not bot_token:
        return 503, {"ok": False, "error": "bot_not_configured"}

    try:
        update = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return 400, {"ok": False, "error": "invalid_json"}

    if not isinstance(update, dict):
        return 400, {"ok": False, "error": "invalid_update"}

    reply = handle_update(update, allowed_user_ids)
    if reply is None:
        return 200, {"ok": True, "ignored": True}

    request = Request(
        url=f"https://api.telegram.org/bot{bot_token}/sendMessage",
        data=json.dumps(reply).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with http_open(request, timeout=10) as response:
            response_body = response.read()
        telegram_result = json.loads(response_body.decode("utf-8"))
    except Exception:
        # Do not leak provider responses, tokens, or network details to callers.
        return 502, {"ok": False, "error": "telegram_api_unavailable"}

    if not isinstance(telegram_result, dict) or not telegram_result.get("ok"):
        return 502, {"ok": False, "error": "telegram_api_rejected_request"}

    return 200, {"ok": True, "replied": True}
