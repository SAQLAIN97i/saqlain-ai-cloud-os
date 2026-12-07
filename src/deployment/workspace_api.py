"""Reference authenticated workspace API factory for a persistent private host.

The WSGI application is deliberately lazy: importing this module does not read
secrets or create storage. The first request builds stores from environment
configuration and fails closed when authentication is not configured.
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
from src.auth.identity import Actor, TokenAuthenticator
from src.jobs.sqlite_queue import SQLiteJobQueue
from src.multimodal.voice_library import VoiceLibraryStore
from src.multimodal.pipeline import PerceptionService
from src.multimodal.config import build_local_provider_router, build_local_video_extractor
from src.tasks.api import create_app
from src.tasks.store import TaskStore
from src.video.assets import MediaAssetStore
from src.video.outputs import RenderOutputStore
from src.video.projects import VideoProjectStore
from src.mausbot.control import MausBotCoordinator, MausBotRegistry, SQLitePlanStore
from src.mausbot.http import MausBotHTTPAPI
from src.mausbot.models import OpenAICompatibleChatAdapter
from src.deployment.local_model import register_local_chat_model


def _root(env: Mapping[str, str]) -> Path:
    raw = env.get("SAQLAIN_DATA_DIR", "/var/lib/saqlain-ai-cloud-os")
    root = Path(raw).expanduser()
    if not root.is_absolute():
        raise ValueError("SAQLAIN_DATA_DIR must be an absolute path.")
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    if os.name == "posix":
        os.chmod(root, 0o700)
    return root


def _data_path(env: Mapping[str, str], key: str, default_name: str, root: Path) -> Path:
    raw = env.get(key)
    path = Path(raw).expanduser() if raw else root / default_name
    if not path.is_absolute():
        raise ValueError(f"{key} must be an absolute path.")
    return path


def _authenticator(env: Mapping[str, str]) -> tuple[TokenAuthenticator, str, str]:
    raw = env.get("SAQLAIN_API_CREDENTIALS_JSON", "").strip()
    if raw:
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValueError("SAQLAIN_API_CREDENTIALS_JSON must be valid JSON.") from exc
        if not isinstance(data, dict) or not data:
            raise ValueError("SAQLAIN_API_CREDENTIALS_JSON must be a non-empty object.")
        credentials = {}
        for token, spec in data.items():
            if not isinstance(spec, dict):
                raise ValueError("Each API credential must map to an actor object.")
            credentials[token] = Actor(spec.get("actor_id"), spec.get("role", "user"))
        first_token, first_actor = next(iter(credentials.items()))
        return TokenAuthenticator(credentials), first_token, first_actor.actor_id

    token = env.get("SAQLAIN_API_TOKEN", "")
    actor_id = env.get("SAQLAIN_ACTOR_ID", "")
    if not token or not actor_id:
        raise ValueError("Set SAQLAIN_API_TOKEN and SAQLAIN_ACTOR_ID, or SAQLAIN_API_CREDENTIALS_JSON.")
    actor = Actor(actor_id, env.get("SAQLAIN_API_ROLE", "admin"))
    return TokenAuthenticator({token: actor}), token, actor.actor_id


def build_application(environ: Mapping[str, str] | None = None) -> Callable:
    """Build the authenticated WSGI API and all persistent stores.

    The same SAQLAIN_DATA_DIR and explicit path overrides must be used by the
    dedicated video worker and the MCP process.
    """
    env = os.environ if environ is None else environ
    root = _root(env)
    authenticator, api_token, default_actor = _authenticator(env)

    tasks = TaskStore(_data_path(env, "TASK_STORE_PATH", "tasks.json", root))
    approvals = ApprovalStore(_data_path(env, "APPROVAL_STORE_PATH", "approvals.json", root))
    agents = AgentRegistry(_data_path(env, "AGENT_REGISTRY_PATH", "agents.json", root))
    queue = SQLiteJobQueue(_data_path(env, "JOB_QUEUE_PATH", "jobs.sqlite3", root))
    projects = VideoProjectStore(_data_path(env, "VIDEO_PROJECTS_PATH", "video-projects.json", root))
    assets = MediaAssetStore(_data_path(env, "MEDIA_ASSETS_ROOT", "media-assets", root))
    voices = VoiceLibraryStore(_data_path(env, "VOICE_LIBRARY_PATH", "voice-library.json", root), assets)
    perception = PerceptionService(assets, build_local_provider_router(env), build_local_video_extractor(env))
    outputs = RenderOutputStore(_data_path(env, "RENDER_OUTPUTS_ROOT", "render-outputs", root))
    mausbot_registry = MausBotRegistry(_data_path(env, "MAUSBOT_REGISTRY_PATH", "mausbot-registry.json", root))
    actor_ids = {default_actor}
    raw_credentials = env.get("SAQLAIN_API_CREDENTIALS_JSON", "").strip()
    if raw_credentials:
        credentials = json.loads(raw_credentials)
        actor_ids.update(spec["actor_id"] for spec in credentials.values())
    local_model_adapters = {}
    local_model_api_key = env.get("SAQLAIN_LOCAL_MODEL_API_KEY") or env.get("LOCALAI_API_KEY") or None
    for owner_id in actor_ids:
        register_local_chat_model(mausbot_registry, owner_id, env)
        for model in mausbot_registry.list_models(owner_id):
            if model.get("provider", "").lower() == "localai" and model.get("endpoint"):
                local_model_adapters[model["id"]] = OpenAICompatibleChatAdapter(
                    model["endpoint"], model["model_name"],
                    data_policy="local", api_key=local_model_api_key,
                )
    mausbot_plans = SQLitePlanStore(_data_path(env, "MAUSBOT_PLAN_STORE_PATH", "mausbot-plans.sqlite3", root))
    mausbot_coordinator = MausBotCoordinator(
        mausbot_registry, model_adapters=local_model_adapters, plan_store=mausbot_plans,
    )

    workspace_app = create_app(
        tasks,
        api_token,
        approval_store=approvals,
        agent_registry=agents,
        authenticated_actor=default_actor,
        job_queue=queue,
        token_authenticator=authenticator,
        render_output_store=outputs,
        video_project_store=projects,
        media_asset_store=assets,
        voice_library_store=voices,
        perception_service=perception,
    )
    return MausBotHTTPAPI(
        workspace_app, mausbot_registry, mausbot_coordinator,
        api_token, default_actor, token_authenticator=authenticator,
        task_store=tasks, agent_registry=agents, job_queue=queue, approval_store=approvals,
    )


_application: Callable | None = None
_application_lock = threading.Lock()


def application(environ, start_response):
    """Lazy WSGI entrypoint: SAQLAIN_API_* secrets are read on first request."""
    global _application
    if _application is None:
        with _application_lock:
            if _application is None:
                _application = build_application()
    return _application(environ, start_response)
