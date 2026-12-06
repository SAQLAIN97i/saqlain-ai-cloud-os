"""Environment-based configuration for the Telegram adapter."""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Mapping, Set

from .handler import parse_allowed_user_ids


@dataclass(frozen=True)
class TelegramConfig:
    bot_token: str
    webhook_secret: str
    allowed_user_ids: Set[int]


def load_config(environ: Mapping[str, str] | None = None) -> TelegramConfig:
    """Load and validate required settings without printing or logging secrets."""
    values = os.environ if environ is None else environ
    bot_token = values.get("TELEGRAM_BOT_TOKEN", "").strip()
    webhook_secret = values.get("TELEGRAM_WEBHOOK_SECRET", "").strip()
    raw_allowed_ids = values.get("TELEGRAM_ALLOWED_USER_IDS", "")

    missing = [
        name
        for name, value in (
            ("TELEGRAM_BOT_TOKEN", bot_token),
            ("TELEGRAM_WEBHOOK_SECRET", webhook_secret),
            ("TELEGRAM_ALLOWED_USER_IDS", raw_allowed_ids.strip()),
        )
        if not value
    ]
    if missing:
        raise ValueError("Missing required configuration: " + ", ".join(missing))

    if len(webhook_secret) > 256:
        raise ValueError("TELEGRAM_WEBHOOK_SECRET must be at most 256 characters.")

    allowed_user_ids = parse_allowed_user_ids(raw_allowed_ids)
    if not allowed_user_ids:
        raise ValueError("At least one allowed Telegram user ID is required.")

    return TelegramConfig(
        bot_token=bot_token,
        webhook_secret=webhook_secret,
        allowed_user_ids=allowed_user_ids,
    )
