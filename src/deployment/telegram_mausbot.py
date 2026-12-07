"""Persistent-store factory for the Telegram-to-MausBot integration."""
from __future__ import annotations

import json
import os
from pathlib import Path

from src.agents.registry import AgentRegistry
from src.approvals.store import ApprovalStore
from src.jobs.sqlite_queue import SQLiteJobQueue
from src.mausbot.control import MausBotCoordinator, MausBotRegistry, SQLitePlanStore
from src.mausbot.models import OpenAICompatibleChatAdapter
from src.deployment.local_model import register_local_chat_model
from src.multimodal.config import build_local_provider_router, build_local_video_extractor
from src.multimodal.pipeline import PerceptionService
from src.video.assets import MediaAssetStore
from src.tasks.store import TaskStore
from src.telegram.config import TelegramConfig
from src.telegram.mausbot_handler import MausBotTelegramHandler


def _path(name: str, default: str, root: Path) -> Path:
    raw = os.environ.get(name)
    path = Path(raw).expanduser() if raw else root / default
    if not path.is_absolute():
        raise ValueError(f"{name} must be an absolute path.")
    return path


def _owner_map(config: TelegramConfig) -> dict[int, str]:
    raw = os.environ.get("TELEGRAM_ACTOR_MAP_JSON", "").strip()
    if raw:
        try:
            values = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValueError("TELEGRAM_ACTOR_MAP_JSON must be valid JSON.") from exc
        if not isinstance(values, dict):
            raise ValueError("TELEGRAM_ACTOR_MAP_JSON must be an object.")
        mapping = {}
        for key, owner_id in values.items():
            if not isinstance(key, str) or not key.isdigit() or not isinstance(owner_id, str) or not owner_id.strip():
                raise ValueError("TELEGRAM_ACTOR_MAP_JSON must map numeric Telegram IDs to owner IDs.")
            mapping[int(key)] = owner_id.strip()
    else:
        owner_id = os.environ.get("SAQLAIN_ACTOR_ID", "").strip()
        if not owner_id:
            raise ValueError("SAQLAIN_ACTOR_ID or TELEGRAM_ACTOR_MAP_JSON is required.")
        mapping = {user_id: owner_id for user_id in config.allowed_user_ids}
    if set(mapping) != set(config.allowed_user_ids):
        raise ValueError("Every allowed Telegram user must have exactly one configured owner mapping.")
    if any(len(owner_id) > 120 for owner_id in mapping.values()):
        raise ValueError("Mapped owner IDs must be at most 120 characters.")
    return mapping


def build_handler(config: TelegramConfig) -> MausBotTelegramHandler:
    """Build MausBot using the same persistent stores as the workspace API and workers."""
    if not isinstance(config, TelegramConfig):
        raise TypeError("config must be a TelegramConfig.")
    root = Path(os.environ.get("SAQLAIN_DATA_DIR", "/var/lib/saqlain-ai-cloud-os")).expanduser()
    if not root.is_absolute():
        raise ValueError("SAQLAIN_DATA_DIR must be an absolute path.")
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    if os.name == "posix":
        os.chmod(root, 0o700)

    registry = MausBotRegistry(_path("MAUSBOT_REGISTRY_PATH", "mausbot-registry.json", root))
    owner_map = _owner_map(config)
    model_adapters = {}
    for owner_id in set(owner_map.values()):
        local_model = register_local_chat_model(registry, owner_id, os.environ)
        if local_model and local_model.get("provider", "").lower() == "localai":
            model_adapters[local_model["id"]] = OpenAICompatibleChatAdapter(
                local_model["endpoint"], local_model["model_name"],
                data_policy="local",
                api_key=os.environ.get("SAQLAIN_LOCAL_MODEL_API_KEY") or os.environ.get("LOCALAI_API_KEY") or None,
            )
    tasks = TaskStore(_path("TASK_STORE_PATH", "tasks.json", root))
    agents = AgentRegistry(_path("AGENT_REGISTRY_PATH", "agents.json", root))
    queue = SQLiteJobQueue(_path("JOB_QUEUE_PATH", "jobs.sqlite3", root))
    approvals = ApprovalStore(_path("APPROVAL_STORE_PATH", "approvals.json", root))
    plan_store = SQLitePlanStore(_path("MAUSBOT_PLAN_STORE_PATH", "mausbot-plans.sqlite3", root))
    coordinator = MausBotCoordinator(
        registry, model_adapters=model_adapters, plan_store=plan_store,
    )
    media_assets = MediaAssetStore(_path("MEDIA_ASSETS_ROOT", "media-assets", root))
    perception = PerceptionService(media_assets, build_local_provider_router(), build_local_video_extractor())
    max_media_bytes = int(os.environ.get("TELEGRAM_MEDIA_MAX_BYTES", "20000000"))
    background_value = os.environ.get("TELEGRAM_MEDIA_BACKGROUND", "1").strip().lower()
    if background_value in {"1", "true", "yes", "on"}:
        media_background = True
    elif background_value in {"0", "false", "no", "off"}:
        media_background = False
    else:
        raise ValueError("TELEGRAM_MEDIA_BACKGROUND must be a boolean value.")
    return MausBotTelegramHandler(
        coordinator, registry, tasks, agents, queue, approvals,
        owner_map, bot_token=config.bot_token,
        media_assets=media_assets, perception_service=perception,
        max_media_bytes=max_media_bytes, media_background=media_background,
        max_concurrent_media_jobs=int(os.environ.get("TELEGRAM_MEDIA_MAX_CONCURRENT", "2")),
    )
