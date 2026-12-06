"""Dependency-free WSGI adapter for Telegram webhook deployments."""
from __future__ import annotations

import json
import os
from typing import Callable
from urllib.request import urlopen

from .config import TelegramConfig, load_config
from .webhook import process_webhook

MAX_WEBHOOK_BODY_BYTES = 1_048_576


def create_app(
    config: TelegramConfig | None,
    *,
    http_open: Callable = urlopen,
    max_body_bytes: int = MAX_WEBHOOK_BODY_BYTES,
    update_handler=None,
):
    """Create a WSGI app; HTTPS termination belongs to the hosting platform."""
    if not isinstance(max_body_bytes, int) or isinstance(max_body_bytes, bool) or max_body_bytes < 1:
        raise ValueError("max_body_bytes must be a positive integer.")
    if update_handler is not None and not callable(update_handler):
        raise ValueError("update_handler must be callable when supplied.")

    def respond(start_response, status: str, payload: dict):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        start_response(status, [
            ("Content-Type", "application/json; charset=utf-8"),
            ("Content-Length", str(len(body))),
            ("Cache-Control", "no-store"),
            ("X-Content-Type-Options", "nosniff"),
        ])
        return [body]

    def app(environ, start_response):
        method = environ.get("REQUEST_METHOD", "GET").upper()
        path = environ.get("PATH_INFO", "/")
        if method == "GET" and path == "/health":
            return respond(start_response, "200 OK", {"ok": True, "service": "telegram-webhook"})
        if method == "GET" and path == "/ready":
            if config is None:
                return respond(start_response, "503 Service Unavailable",
                               {"ok": False, "error": "telegram_not_configured"})
            return respond(start_response, "200 OK", {"ok": True, "service": "telegram-webhook"})
        if path != "/telegram/webhook":
            return respond(start_response, "404 Not Found", {"ok": False, "error": "not_found"})
        if method != "POST":
            return respond(start_response, "405 Method Not Allowed", {"ok": False, "error": "method_not_allowed"})
        if config is None:
            return respond(start_response, "503 Service Unavailable",
                           {"ok": False, "error": "telegram_not_configured"})

        raw_length = environ.get("CONTENT_LENGTH", "")
        if not raw_length:
            return respond(start_response, "411 Length Required", {"ok": False, "error": "content_length_required"})
        try:
            length = int(raw_length)
        except (TypeError, ValueError):
            return respond(start_response, "400 Bad Request", {"ok": False, "error": "invalid_content_length"})
        if length < 0:
            return respond(start_response, "400 Bad Request", {"ok": False, "error": "invalid_content_length"})
        if length > max_body_bytes:
            return respond(start_response, "413 Payload Too Large", {"ok": False, "error": "body_too_large"})
        try:
            body = environ["wsgi.input"].read(length)
        except (KeyError, OSError, ValueError):
            return respond(start_response, "400 Bad Request", {"ok": False, "error": "invalid_request_body"})

        headers = {
            "X-Telegram-Bot-Api-Secret-Token":
                environ.get("HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN", "")
        }
        status_code, payload = process_webhook(
            headers, body, bot_token=config.bot_token,
            webhook_secret=config.webhook_secret,
            allowed_user_ids=config.allowed_user_ids,
            http_open=http_open,
            update_handler=update_handler,
        )
        status_text = {
            200: "200 OK", 400: "400 Bad Request", 401: "401 Unauthorized",
            502: "502 Bad Gateway", 503: "503 Service Unavailable",
        }.get(status_code, "500 Internal Server Error")
        return respond(start_response, status_text, payload)

    return app


_default_app = None


def application(environ, start_response):
    """Gunicorn/WSGI callable; configuration is loaded lazily at first request."""
    global _default_app
    if _default_app is None:
        try:
            config = load_config()
            enabled = os.environ.get("TELEGRAM_MAUSBOT_ENABLED", "0").strip().lower()
            if enabled in {"1", "true", "yes", "on"}:
                from src.deployment.telegram_mausbot import build_handler
                _default_app = create_app(config, update_handler=build_handler(config).handle_update)
            elif enabled in {"0", "false", "no", "off", ""}:
                _default_app = create_app(config)
            else:
                raise ValueError("TELEGRAM_MAUSBOT_ENABLED must be a boolean value.")
        except (ValueError, OSError):
            # Keep health checks available while readiness reports misconfiguration.
            _default_app = create_app(None)
    return _default_app(environ, start_response)
