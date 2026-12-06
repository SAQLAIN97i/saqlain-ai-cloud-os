"""WSGI Telegram webhook entrypoint wired to MausBot and local multimodal services.

Deploy this module behind HTTPS at /telegram/webhook, then register that URL
with Telegram using TELEGRAM_WEBHOOK_SECRET. It starts no server by itself.
"""
from __future__ import annotations

import json
import os
import threading
from collections.abc import Mapping
from pathlib import Path
from typing import Callable

from src.agents.registry import AgentRegistry
from src.approvals.store import ApprovalStore
from src.jobs.sqlite_queue import SQLiteJobQueue
from src.mausbot.control import MausBotCoordinator, MausBotRegistry, SQLitePlanStore
from src.multimodal.config import build_local_provider_router, build_local_video_extractor
from src.multimodal.pipeline import PerceptionService
from src.telegram.config import load_config
from src.telegram.mausbot_handler import MausBotTelegramHandler
from src.telegram.mausbot_handler import parse_actor_map
from src.telegram.webhook import process_webhook
from src.tasks.store import TaskStore
from src.video.assets import MediaAssetStore


MAX_WEBHOOK_BODY_BYTES = 1_000_000


def _root(env: Mapping[str, str]) -> Path:
    root = Path(env.get("SAQLAIN_DATA_DIR", "/var/lib/saqlain-ai-cloud-os")).expanduser()
    if not root.is_absolute():
        raise ValueError("SAQLAIN_DATA_DIR must be an absolute path.")
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    if os.name == "posix":
        os.chmod(root, 0o700)
    return root


def _path(env: Mapping[str, str], key: str, default_name: str, root: Path) -> Path:
    value = Path(env[key]).expanduser() if env.get(key) else root / default_name
    if not value.is_absolute():
        raise ValueError(f"{key} must be an absolute path.")
    return value


def _bool(env: Mapping[str, str], key: str, default: bool) -> bool:
    raw = env.get(key)
    if raw is None or not raw.strip():
        return default
    value = raw.strip().lower()
    if value in {"1", "true", "yes", "on"}:
        return True
    if value in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"{key} must be a boolean value.")


def build_application(environ: Mapping[str, str] | None = None) -> Callable:
    """Build a Telegram WSGI webhook sharing the workspace's durable stores."""
    env = os.environ if environ is None else environ
    config = load_config(env)
    actor_map = parse_actor_map(env.get("TELEGRAM_ACTOR_MAP_JSON", ""))
    if not actor_map:
        default_actor = env.get("SAQLAIN_ACTOR_ID", "").strip()
        if len(config.allowed_user_ids) != 1 or not default_actor:
            raise ValueError("Set TELEGRAM_ACTOR_MAP_JSON for every allowed user, or configure one allowed user and SAQLAIN_ACTOR_ID.")
        actor_map = {next(iter(config.allowed_user_ids)): default_actor}
    if set(actor_map) != set(config.allowed_user_ids):
        raise ValueError("TELEGRAM_ACTOR_MAP_JSON must map every and only configured allowed Telegram user ID.")

    root = _root(env)
    tasks = TaskStore(_path(env, "TASK_STORE_PATH", "tasks.json", root))
    approvals = ApprovalStore(_path(env, "APPROVAL_STORE_PATH", "approvals.json", root))
    agents = AgentRegistry(_path(env, "AGENT_REGISTRY_PATH", "agents.json", root))
    queue = SQLiteJobQueue(_path(env, "JOB_QUEUE_PATH", "jobs.sqlite3", root))
    registry = MausBotRegistry(_path(env, "MAUSBOT_REGISTRY_PATH", "mausbot-registry.json", root))
    plans = SQLitePlanStore(_path(env, "MAUSBOT_PLAN_STORE_PATH", "mausbot-plans.sqlite3", root))
    coordinator = MausBotCoordinator(registry, plan_store=plans)
    assets = MediaAssetStore(_path(env, "MEDIA_ASSETS_ROOT", "media-assets", root))
    perception = PerceptionService(
        assets, build_local_provider_router(env), build_local_video_extractor(env),
    )
    handler = MausBotTelegramHandler(
        coordinator, registry, tasks, agents, queue, approvals, actor_map,
        bot_token=config.bot_token, media_assets=assets, perception_service=perception,
        max_media_bytes=int(env.get("TELEGRAM_MAX_MEDIA_BYTES", "20000000")),
        media_background=_bool(env, "TELEGRAM_MEDIA_BACKGROUND", True),
        max_concurrent_media_jobs=int(env.get("TELEGRAM_MAX_CONCURRENT_MEDIA_JOBS", "2")),
    )

    def application(environ, start_response):
        path = environ.get("PATH_INFO", "/")
        method = environ.get("REQUEST_METHOD", "GET").upper()
        if path != "/telegram/webhook":
            body = json.dumps({"ok": False, "error": "not_found"}).encode()
            start_response("404 Not Found", [("Content-Type", "application/json"), ("Content-Length", str(len(body)))])
            return [body]
        if method != "POST":
            body = json.dumps({"ok": False, "error": "method_not_allowed"}).encode()
            start_response("405 Method Not Allowed", [("Content-Type", "application/json"), ("Content-Length", str(len(body)))])
            return [body]
        try:
            length = int(environ.get("CONTENT_LENGTH") or "0")
        except ValueError:
            length = -1
        if length < 0 or length > MAX_WEBHOOK_BODY_BYTES:
            body = json.dumps({"ok": False, "error": "invalid_content_length"}).encode()
            start_response("413 Payload Too Large" if length > MAX_WEBHOOK_BODY_BYTES else "400 Bad Request",
                           [("Content-Type", "application/json"), ("Content-Length", str(len(body)))])
            return [body]
        try:
            raw = environ["wsgi.input"].read(length)
        except (KeyError, OSError):
            raw = b""
        headers = {
            "X-Telegram-Bot-Api-Secret-Token": environ.get("HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN", ""),
        }
        status_code, payload = process_webhook(
            headers, raw, bot_token=config.bot_token,
            webhook_secret=config.webhook_secret,
            allowed_user_ids=config.allowed_user_ids,
            update_handler=handler.handle_update,
        )
        reason = {
            200: "OK", 400: "Bad Request", 401: "Unauthorized",
            500: "Internal Server Error", 502: "Bad Gateway", 503: "Service Unavailable",
        }.get(status_code, "Error")
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        start_response(f"{status_code} {reason}", [
            ("Content-Type", "application/json; charset=utf-8"),
            ("Content-Length", str(len(body))),
            ("Cache-Control", "no-store"),
        ])
        return [body]

    return application


_application: Callable | None = None
_application_lock = threading.Lock()


def application(environ, start_response):
    """Lazy WSGI entrypoint for gunicorn or another WSGI host."""
    global _application
    if _application is None:
        with _application_lock:
            if _application is None:
                _application = build_application()
    return _application(environ, start_response)
