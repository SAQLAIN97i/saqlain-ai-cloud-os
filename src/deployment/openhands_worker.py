"""Tenant-scoped OpenHands CLI worker factory."""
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
from src.mausbot.openhands import OpenHandsCLIAdapter
from src.mausbot.queue_adapter import OpenHandsQueueAdapter
from src.tasks.store import TaskStore


def _path(env_name: str, default_name: str, root: Path) -> Path:
    raw = os.environ.get(env_name)
    path = Path(raw).expanduser() if raw else root / default_name
    if not path.is_absolute():
        raise ValueError(f"{env_name} must be an absolute path.")
    return path


def build_supervisor() -> WorkerSupervisor:
    if os.environ.get("MAUSBOT_OPENHANDS_ENABLED", "0").strip().lower() not in {"1", "true", "yes", "on"}:
        raise ValueError("Set MAUSBOT_OPENHANDS_ENABLED=1 to enable the OpenHands worker.")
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
    registry = MausBotRegistry(_path("MAUSBOT_REGISTRY_PATH", "mausbot-registry.json", root))

    workspace = os.environ.get("MAUSBOT_OPENHANDS_WORKSPACE_DIR", "").strip()
    model = os.environ.get("MAUSBOT_OPENHANDS_MODEL", "").strip()
    endpoint = os.environ.get("MAUSBOT_OPENHANDS_BASE_URL", "http://127.0.0.1:8000/v1").strip()
    if not workspace or not model:
        raise ValueError("MAUSBOT_OPENHANDS_WORKSPACE_DIR and MAUSBOT_OPENHANDS_MODEL are required.")
    lease_seconds = int(os.environ.get("SAQLAIN_WORKER_LEASE_SECONDS", "3600"))
    adapter = OpenHandsCLIAdapter(
        workspace, model, endpoint,
        executable=os.environ.get("MAUSBOT_OPENHANDS_EXECUTABLE", "openhands"),
        api_key=os.environ.get("MAUSBOT_OPENHANDS_API_KEY") or None,
        timeout_seconds=int(os.environ.get("MAUSBOT_OPENHANDS_TIMEOUT_SECONDS", "1800")),
    )
    job_adapter = OpenHandsQueueAdapter(adapter, approvals, lease_seconds=lease_seconds)

    if not any(row.get("id") == "openhands" for row in agents.list_agents(owner_id=actor_id)):
        agents.register("openhands", "OpenHands", "Autonomous coding agent", "openhands-cli", owner_id=actor_id)
    agents.update_state("openhands", "configured", owner_id=actor_id)
    if not any(row.get("id") == "openhands" for row in registry.list_agents(owner_id=actor_id)):
        registry.register_agent(
            "openhands", "OpenHands", "openhands-cli", "cli_adapter",
            ["general", "coding", "code_review", "refactor", "testing", "tools"],
            owner_id=actor_id, state="configured", requires_approval=True,
        )
    else:
        registry.update_agent_state("openhands", "configured", owner_id=actor_id)

    worker_id = os.environ.get("SAQLAIN_WORKER_ID", socket.gethostname() or "openhands-worker")
    worker = Worker(queue, agents, {"openhands": job_adapter}, worker_id,
                    lease_seconds=lease_seconds, tasks=tasks, owner_id=actor_id)
    return WorkerSupervisor(
        worker,
        idle_poll_seconds=float(os.environ.get("SAQLAIN_WORKER_IDLE_POLL_SECONDS", "2")),
    )
