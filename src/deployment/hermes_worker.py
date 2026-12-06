"""Dedicated tenant-scoped worker factory for Hermes Agent CLI."""
from __future__ import annotations

import os
import socket
from pathlib import Path

from src.agents.registry import AgentRegistry
from src.approvals.store import ApprovalStore
from src.jobs.sqlite_queue import SQLiteJobQueue
from src.jobs.supervisor import WorkerSupervisor
from src.jobs.worker import Worker
from src.mausbot.control import MausBotRegistry
from src.mausbot.hermes import HermesCLIAdapter
from src.mausbot.queue_adapter import HermesQueueAdapter
from src.tasks.store import TaskStore


def _path(env_name: str, default_name: str, root: Path) -> Path:
    raw = os.environ.get(env_name)
    path = Path(raw).expanduser() if raw else root / default_name
    if not path.is_absolute():
        raise ValueError(f"{env_name} must be an absolute path.")
    return path


def _enabled() -> bool:
    value = os.environ.get("MAUSBOT_HERMES_ENABLED", "0").strip().lower()
    if value in {"1", "true", "yes", "on"}:
        return True
    if value in {"0", "false", "no", "off", ""}:
        return False
    raise ValueError("MAUSBOT_HERMES_ENABLED must be a boolean value.")


def build_supervisor() -> WorkerSupervisor:
    """Build a dedicated Hermes worker for one authenticated actor."""
    if not _enabled():
        raise ValueError("Set MAUSBOT_HERMES_ENABLED=1 to enable the Hermes worker.")
    actor_id = os.environ.get("SAQLAIN_ACTOR_ID", "").strip()
    if not actor_id or len(actor_id) > 120:
        raise ValueError("SAQLAIN_ACTOR_ID is required for a tenant-isolated worker.")

    root = Path(os.environ.get("SAQLAIN_DATA_DIR", "/var/lib/saqlain-ai-cloud-os")).expanduser()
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

    workspace = os.environ.get("MAUSBOT_HERMES_WORKSPACE_DIR", "").strip()
    if not workspace:
        raise ValueError("MAUSBOT_HERMES_WORKSPACE_DIR must point to a trusted project directory.")
    model = os.environ.get("MAUSBOT_HERMES_MODEL", "").strip()
    if not model:
        raise ValueError("MAUSBOT_HERMES_MODEL must explicitly select a local model.")
    provider = os.environ.get("MAUSBOT_HERMES_PROVIDER", "lmstudio").strip()
    base_url = os.environ.get("MAUSBOT_HERMES_BASE_URL") or None
    toolsets = [
        item.strip() for item in os.environ.get("MAUSBOT_HERMES_TOOLSETS", "").split(",")
        if item.strip()
    ]
    env_allowlist = tuple(
        item.strip() for item in os.environ.get("MAUSBOT_HERMES_ENV_ALLOWLIST", "").split(",")
        if item.strip()
    ) or None
    adapter = HermesCLIAdapter(
        workspace, model,
        executable=os.environ.get("MAUSBOT_HERMES_EXECUTABLE", "hermes"),
        provider=provider, base_url=base_url, toolsets=toolsets,
        max_turns=int(os.environ.get("MAUSBOT_HERMES_MAX_TURNS", "40")),
        timeout_seconds=int(os.environ.get("MAUSBOT_HERMES_TIMEOUT_SECONDS", "1800")),
        env_allowlist=env_allowlist,
    )
    job_adapter = HermesQueueAdapter(
        adapter, approvals,
        lease_seconds=int(os.environ.get("SAQLAIN_WORKER_LEASE_SECONDS", "3600")),
    )

    registered = next(
        (row for row in agents.list_agents(owner_id=actor_id) if row.get("id") == "hermes"),
        None,
    )
    if registered is None:
        agents.register("hermes", "Hermes Agent", "General local AI agent", "hermes-cli", owner_id=actor_id)
    agents.update_state("hermes", "configured", owner_id=actor_id)

    if not any(row.get("id") == "hermes" for row in mausbot_registry.list_agents(owner_id=actor_id)):
        mausbot_registry.register_agent(
            "hermes", "Hermes Agent", "hermes", "cli_adapter",
            ["general", "coding", "tools"], owner_id=actor_id,
            state="configured", requires_approval=True,
        )
    else:
        mausbot_registry.update_agent_state("hermes", "configured", owner_id=actor_id)
    if not any(row.get("id") == "hermes-local" for row in mausbot_registry.list_models(owner_id=actor_id)):
        mausbot_registry.register_model(
            "hermes-local", provider, model, ["general", "coding"],
            owner_id=actor_id, data_policy="local", priority=60,
        )

    worker_id = os.environ.get("SAQLAIN_WORKER_ID", socket.gethostname() or "hermes-worker")
    worker = Worker(queue, agents, {"hermes": job_adapter}, worker_id,
                    lease_seconds=int(os.environ.get("SAQLAIN_WORKER_LEASE_SECONDS", "3600")),
                    tasks=tasks)
    return WorkerSupervisor(
        worker,
        idle_poll_seconds=float(os.environ.get("SAQLAIN_WORKER_IDLE_POLL_SECONDS", "2")),
    )
