"""Tenant-scoped factory for one configured MCP stdio agent worker."""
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
from src.mausbot.mcp_agent import MCPToolAgentAdapter
from src.mausbot.queue_adapter import MCPAgentQueueAdapter
from src.tasks.store import TaskStore


def _path(env_name: str, default_name: str, root: Path) -> Path:
    raw = os.environ.get(env_name)
    path = Path(raw).expanduser() if raw else root / default_name
    if not path.is_absolute():
        raise ValueError(f"{env_name} must be an absolute path.")
    return path


def _json_env(name: str, default, expected_type):
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"{name} must contain valid JSON.") from exc
    if not isinstance(value, expected_type):
        raise ValueError(f"{name} has the wrong JSON type.")
    return value


def build_supervisor() -> WorkerSupervisor:
    if os.environ.get("MAUSBOT_MCP_AGENT_ENABLED", "0").strip().lower() not in {"1", "true", "yes", "on"}:
        raise ValueError("Set MAUSBOT_MCP_AGENT_ENABLED=1 to enable this MCP agent worker.")
    actor_id = os.environ.get("SAQLAIN_ACTOR_ID", "").strip()
    if not actor_id or len(actor_id) > 120:
        raise ValueError("SAQLAIN_ACTOR_ID is required for a tenant-isolated worker.")
    root = Path(os.environ.get("SAQLAIN_DATA_DIR", "/var/lib/saqlain-ai-cloud-os")).expanduser()
    if not root.is_absolute():
        raise ValueError("SAQLAIN_DATA_DIR must be an absolute path.")
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    if os.name == "posix":
        os.chmod(root, 0o700)

    agent_id = os.environ.get("MAUSBOT_MCP_AGENT_ID", "").strip()
    name = os.environ.get("MAUSBOT_MCP_AGENT_NAME", "").strip()
    role = os.environ.get("MAUSBOT_MCP_AGENT_ROLE", "External MCP agent").strip()
    command = os.environ.get("MAUSBOT_MCP_SERVER_COMMAND", "").strip()
    tool_name = os.environ.get("MAUSBOT_MCP_TOOL_NAME", "").strip()
    prompt_argument = os.environ.get("MAUSBOT_MCP_PROMPT_ARGUMENT", "prompt").strip()
    if not agent_id or not name or not command or not tool_name:
        raise ValueError("MAUSBOT_MCP_AGENT_ID, NAME, SERVER_COMMAND and TOOL_NAME are required.")
    args = _json_env("MAUSBOT_MCP_SERVER_ARGS_JSON", [], list)
    static_arguments = _json_env("MAUSBOT_MCP_STATIC_ARGUMENTS_JSON", {}, dict)
    server_env = _json_env("MAUSBOT_MCP_SERVER_ENV_JSON", {}, dict)
    capabilities = _json_env("MAUSBOT_MCP_CAPABILITIES_JSON", ["general"], list)
    if not capabilities or any(not isinstance(item, str) or not item.strip() for item in capabilities):
        raise ValueError("MAUSBOT_MCP_CAPABILITIES_JSON must be a non-empty string list.")

    queue = SQLiteJobQueue(_path("JOB_QUEUE_PATH", "jobs.sqlite3", root))
    agents = AgentRegistry(_path("AGENT_REGISTRY_PATH", "agents.json", root))
    tasks = TaskStore(_path("TASK_STORE_PATH", "tasks.json", root))
    approvals = ApprovalStore(_path("APPROVAL_STORE_PATH", "approvals.json", root))
    registry = MausBotRegistry(_path("MAUSBOT_REGISTRY_PATH", "mausbot-registry.json", root))

    lease_seconds = int(os.environ.get("SAQLAIN_WORKER_LEASE_SECONDS", "3600"))
    adapter = MCPToolAgentAdapter(
        command, args, tool_name, prompt_argument=prompt_argument,
        static_arguments=static_arguments, server_env=server_env,
        timeout_seconds=int(os.environ.get("MAUSBOT_MCP_TIMEOUT_SECONDS", "1800")),
        max_output_bytes=int(os.environ.get("MAUSBOT_MCP_MAX_OUTPUT_BYTES", "8000000")),
        max_protocol_line_bytes=int(os.environ.get("MAUSBOT_MCP_MAX_LINE_BYTES", "1000000")),
        protocol_version=os.environ.get("MAUSBOT_MCP_PROTOCOL_VERSION", "2025-06-18"),
    )
    job_adapter = MCPAgentQueueAdapter(adapter, approvals, agent_id, lease_seconds=lease_seconds)

    if not any(row.get("id") == agent_id for row in agents.list_agents(owner_id=actor_id)):
        agents.register(agent_id, name, role, "mcp-stdio", owner_id=actor_id)
    agents.update_state(agent_id, "configured", owner_id=actor_id)
    if not any(row.get("id") == agent_id for row in registry.list_agents(owner_id=actor_id)):
        registry.register_agent(
            agent_id, name, "mcp_stdio", "mcp-stdio", capabilities,
            owner_id=actor_id, state="configured", requires_approval=True,
        )
    else:
        registry.update_agent_state(agent_id, "configured", owner_id=actor_id)

    worker_id = os.environ.get("SAQLAIN_WORKER_ID", socket.gethostname() or "mcp-agent-worker")
    worker = Worker(queue, agents, {agent_id: job_adapter}, worker_id,
                    lease_seconds=lease_seconds, tasks=tasks, owner_id=actor_id)
    return WorkerSupervisor(
        worker,
        idle_poll_seconds=float(os.environ.get("SAQLAIN_WORKER_IDLE_POLL_SECONDS", "2")),
    )
