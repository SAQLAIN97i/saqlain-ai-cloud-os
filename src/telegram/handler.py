"""Framework-neutral Telegram update handler.

This module contains only the authorization and reply logic. An HTTP/webhook
adapter can call handle_update() once the deployment runtime is selected.
"""
from __future__ import annotations

from typing import Any, Dict, Optional, Set


ACKNOWLEDGEMENT = "Saqlain AI Cloud OS is connected."


def parse_allowed_user_ids(raw_value: str) -> Set[int]:
    """Parse comma-separated Telegram numeric user IDs."""
    allowed: Set[int] = set()
    for item in raw_value.split(","):
        item = item.strip()
        if not item:
            continue
        if not item.isdigit():
            raise ValueError("Allowed Telegram user IDs must be numeric.")
        allowed.add(int(item))
    return allowed


def handle_update(
    update: Dict[str, Any], allowed_user_ids: Set[int]
) -> Optional[Dict[str, Any]]:
    """Return a safe sendMessage payload, or None for unauthorized/invalid updates."""
    message = update.get("message")
    if not isinstance(message, dict):
        return None

    sender = message.get("from")
    chat = message.get("chat")
    if not isinstance(sender, dict) or not isinstance(chat, dict):
        return None

    user_id = sender.get("id")
    chat_id = chat.get("id")
    if not isinstance(user_id, int) or not isinstance(chat_id, int):
        return None

    if user_id not in allowed_user_ids:
        return None

    text = message.get("text")
    if not isinstance(text, str) or not text.strip():
        return None

    return {"chat_id": chat_id, "text": ACKNOWLEDGEMENT}
