"""Trusted deployment factory for an OpenCode-backed MausBot coding worker.

Run as a dedicated worker for one actor. OpenCode must already be installed
and serving on loopback, with its project directory restricted to a trusted
workspace. No user payload can choose the executable, URL, or project path.
"""
from __future__ import annotations

import json
import os
import socket
from pathlib import Path

from src.agents.registry import AgentRegistry
from src.approvals.store import ApprovalStore
from src.jobs.sqlite_queue import SQLiteJobQueue
from src.jobs.supervisor import WorkerSupervisor
from src.jobs.worker import Worker
from src.mausbot.control import MausBotRegistry
from src.mausbot.opencode import OpenCodeHTTPAdapter
from src.mausbot.queue_adapter import OpenCodeQueueAdapter
from src.tasks.store import TaskStore


def _path(env_name: str, default_name: str, root: Path) -> Path:
    raw = os.environ.get(env_name)
    path = Path(raw).expanduser() if raw else root / default_name
    if not path.is_absolute():
        raise ValueError(f"{env_name} must be an absolute path.")
    return path


def _enabled(name: str) -> bool:
    raw = os.environ.get(name, "0").strip().lower()
    if raw in {"1", "true", "yes", "on"}:
        return True
    if raw in {"0", "false", "no", "off", ""}:
        return False
    raise ValueError(f"{name} must be a boolean value.")


def build_supervisor() -> WorkerSupervisor:
    """Build a dedicated OpenCode worker for the configured actor."""
    if not _enabled("MAUSBOT_OPENCODE_ENABLED"):
        raise ValueError("Set MAUSBOT_OPENCODE_ENABLED=1 to enable the OpenCode worker.")
    actor_id = os.environ.get("SAQLAIN_ACTOR_ID", "").strip()
    if not actor_id or len(actor_id) > 120:
        raise ValueError("SAQLAIN_ACTOR_ID is required for a tenant-isolated worker.")

    raw_root = os.environ.get("SAQLAIN_DATA_DIR", "/var/lib/saqlain-ai-cloud-os")
    root = Path(raw_root).expanduser()
    if not root.is_absolute():
        raise ValueError("SAQLAIN_DATA_DIR must be an absolute path.")
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    if os.name == "posix":
        os.chmod(root, 0o700)

    queue = SQLiteJobQueue(_path("JOB_QUEUE_PATH", "jobs.sqlite3", root))
    agents = AgentRegistry(_path("AGENT_REGISTRY_PATH", "agents.json", root))
    tasks = TaskStore(_path("TASK_STORE_PATH", "tasks.json", root))
    approvals = ApprovalStore(_path("APPROVAL_STORE_PATH", "approvals.json", root))
    mausbot_registry = MausBotRegistry(_path("MAUSBOT_REGISTRY_PATH", "mausbot-registry.json", root))

    base_url = os.environ.get("MAUSBOT_OPENCODE_BASE_URL", "http://127.0.0.1:4096")
    workspace = os.environ.get("MAUSBOT_OPENCODE_WORKSPACE_DIR", "").strip()
    if not workspace:
        raise ValueError("MAUSBOT_OPENCODE_WORKSPACE_DIR must point to a trusted project directory.")
    model_raw = os.environ.get("MAUSBOT_OPENCODE_MODEL_JSON", "").strip()
    if not model_raw:
        raise ValueError("MAUSBOT_OPENCODE_MODEL_JSON must explicitly select a local model.")
    try:
        model = json.loads(model_raw)
    except json.JSONDecodeError as exc:
        raise ValueError("MAUSBOT_OPENCODE_MODEL_JSON must be valid JSON.") from exc
    if not isinstance(model, dict) or set(model) != {"providerID", "modelID"}:
        raise ValueError("MAUSBOT_OPENCODE_MODEL_JSON must contain providerID and modelID.")
    local_providers = {
        item.strip() for item in os.environ.get(
            "MAUSBOT_OPENCODE_LOCAL_PROVIDER_IDS", "ollama,lmstudio,vllm,llamacpp"
        ).split(",") if item.strip()
    }
    if model.get("providerID") not in local_providers:
        raise ValueError("OpenCode worker accepts local model providers only; configure a reviewed local provider ID.")
    timeout = int(os.environ.get("MAUSBOT_OPENCODE_TIMEOUT_SECONDS", "900"))
    lease_seconds = int(os.environ.get("SAQLAIN_WORKER_LEASE_SECONDS", "3600"))
    adapter = OpenCodeHTTPAdapter(
        base_url, workspace,
        agent=os.environ.get("MAUSBOT_OPENCODE_AGENT") or None,
        model=model, password=os.environ.get("MAUSBOT_OPENCODE_PASSWORD") or None,
        timeout_seconds=timeout,
    )
    job_adapter = OpenCodeQueueAdapter(adapter, approvals, lease_seconds=lease_seconds)

    registered = next(
        (row for row in agents.list_agents(owner_id=actor_id) if row.get("id") == "opencode"),
        None,
    )
    if registered is None:
        agents.register("opencode", "OpenCode", "Coding and repository agent",
                        "opencode-http", owner_id=actor_id)
    agents.update_state("opencode", "configured", owner_id=actor_id)

    mausbot_agents = mausbot_registry.list_agents(owner_id=actor_id)
    if not any(row.get("id") == "opencode" for row in mausbot_agents):
        mausbot_registry.register_agent(
            "opencode", "OpenCode", "opencode", "http_server_adapter",
            ["coding", "repository", "terminal"], owner_id=actor_id,
            state="configured", requires_approval=True, endpoint=base_url,
        )
    else:
        mausbot_registry.update_agent_state("opencode", "configured", owner_id=actor_id)
    mausbot_models = mausbot_registry.list_models(owner_id=actor_id)
    if not any(row.get("id") == "opencode-local" for row in mausbot_models):
        mausbot_registry.register_model(
            "opencode-local", model["providerID"], model["modelID"],
            ["coding", "reasoning"], owner_id=actor_id,
            data_policy="local", priority=50,
        )

    worker_id = os.environ.get("SAQLAIN_WORKER_ID", socket.gethostname() or "opencode-worker")
    worker = Worker(
        queue, agents, {"opencode": job_adapter}, worker_id,
        lease_seconds=lease_seconds, tasks=tasks,
    )
    return WorkerSupervisor(
        worker,
        idle_poll_seconds=float(os.environ.get("SAQLAIN_WORKER_IDLE_POLL_SECONDS", "2")),
    )
