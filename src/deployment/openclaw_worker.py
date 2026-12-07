"""Tenant-scoped OpenClaw Gateway worker factory."""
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
from src.mausbot.openclaw import OpenClawHTTPAdapter
from src.mausbot.queue_adapter import OpenClawQueueAdapter
from src.tasks.store import TaskStore


def _path(env_name: str, default_name: str, root: Path) -> Path:
    raw = os.environ.get(env_name)
    path = Path(raw).expanduser() if raw else root / default_name
    if not path.is_absolute():
        raise ValueError(f"{env_name} must be an absolute path.")
    return path


def build_supervisor() -> WorkerSupervisor:
    if os.environ.get("MAUSBOT_OPENCLAW_ENABLED", "0").strip().lower() not in {"1", "true", "yes", "on"}:
        raise ValueError("Set MAUSBOT_OPENCLAW_ENABLED=1 to enable the OpenClaw worker.")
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

    base_url = os.environ.get("MAUSBOT_OPENCLAW_BASE_URL", "http://127.0.0.1:18789/v1").strip()
    token = os.environ.get("MAUSBOT_OPENCLAW_API_TOKEN", "").strip()
    agent_id = os.environ.get("MAUSBOT_OPENCLAW_AGENT_ID", "").strip()
    model = os.environ.get("MAUSBOT_OPENCLAW_MODEL", f"openclaw/{agent_id}").strip()
    if not agent_id:
        raise ValueError("MAUSBOT_OPENCLAW_AGENT_ID must name a dedicated least-privilege OpenClaw agent.")
    if not token:
        raise ValueError("MAUSBOT_OPENCLAW_API_TOKEN is required.")
    lease_seconds = int(os.environ.get("SAQLAIN_WORKER_LEASE_SECONDS", "3600"))
    adapter = OpenClawHTTPAdapter(
        base_url, token, agent_id=agent_id, model=model,
        timeout_seconds=int(os.environ.get("MAUSBOT_OPENCLAW_TIMEOUT_SECONDS", "900")),
    )
    job_adapter = OpenClawQueueAdapter(adapter, approvals, lease_seconds=lease_seconds)

    if not any(row.get("id") == "openclaw" for row in agents.list_agents(owner_id=actor_id)):
        agents.register("openclaw", "OpenClaw", "General-purpose agent runtime", "openclaw-gateway", owner_id=actor_id)
    agents.update_state("openclaw", "configured", owner_id=actor_id)
    if not any(row.get("id") == "openclaw" for row in registry.list_agents(owner_id=actor_id)):
        registry.register_agent(
            "openclaw", "OpenClaw", "openclaw-http", "openai_compatible_http",
            ["general", "coding", "browser", "research", "tools", "multimodal"],
            owner_id=actor_id, state="configured", requires_approval=True,
        )
    else:
        registry.update_agent_state("openclaw", "configured", owner_id=actor_id)

    worker_id = os.environ.get("SAQLAIN_WORKER_ID", socket.gethostname() or "openclaw-worker")
    worker = Worker(queue, agents, {"openclaw": job_adapter}, worker_id,
                    lease_seconds=lease_seconds, tasks=tasks, owner_id=actor_id)
    return WorkerSupervisor(
        worker,
        idle_poll_seconds=float(os.environ.get("SAQLAIN_WORKER_IDLE_POLL_SECONDS", "2")),
    )
