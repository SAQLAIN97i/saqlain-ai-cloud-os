"""Unified tenant-scoped worker for every enabled MausBot specialist.

Unlike the legacy per-agent factories, this factory builds one Worker with a
single shared lease queue and an allowlisted adapter map. Run one process per
authenticated actor; scale horizontally with unique worker IDs.
"""
from __future__ import annotations

import json
import os
import socket
from pathlib import Path
from typing import Any

from src.agents.registry import AgentRegistry
from src.approvals.store import ApprovalStore
from src.jobs.sqlite_queue import SQLiteJobQueue
from src.jobs.supervisor import WorkerSupervisor
from src.jobs.worker import Worker
from src.mausbot.aider import AiderCLIAdapter
from src.mausbot.control import MausBotRegistry, SQLitePlanStore
from src.mausbot.hermes import HermesCLIAdapter
from src.mausbot.mcp_agent import MCPToolAgentAdapter
from src.mausbot.openclaw import OpenClawHTTPAdapter
from src.mausbot.openhands import OpenHandsCLIAdapter
from src.mausbot.opencode import OpenCodeHTTPAdapter
from src.mausbot.queue_adapter import (
    AiderQueueAdapter,
    HermesQueueAdapter,
    MCPAgentQueueAdapter,
    OpenClawQueueAdapter,
    OpenHandsQueueAdapter,
    OpenCodeQueueAdapter,
)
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


def _required(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise ValueError(f"{name} is required when its MausBot agent is enabled.")
    return value


def _json_env(name: str, default: Any, expected_type: type) -> Any:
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


def _register(
    agents: AgentRegistry,
    registry: MausBotRegistry,
    actor_id: str,
    *,
    agent_id: str,
    name: str,
    description: str,
    worker_protocol: str,
    registry_adapter: str,
    registry_protocol: str,
    capabilities: list[str],
    endpoint: str | None = None,
) -> None:
    if not any(row.get("id") == agent_id for row in agents.list_agents(owner_id=actor_id)):
        agents.register(agent_id, name, description, worker_protocol, owner_id=actor_id)
    agents.update_state(agent_id, "configured", owner_id=actor_id)
    if not any(row.get("id") == agent_id for row in registry.list_agents(owner_id=actor_id)):
        registry.register_agent(
            agent_id, name, registry_adapter, registry_protocol, capabilities,
            owner_id=actor_id, state="configured", requires_approval=True,
            endpoint=endpoint,
        )
    else:
        registry.update_agent_state(agent_id, "configured", owner_id=actor_id)


def build_supervisor() -> WorkerSupervisor:
    """Build one shared queue worker containing all explicitly enabled agents."""
    actor_id = _required("SAQLAIN_ACTOR_ID")
    if len(actor_id) > 120:
        raise ValueError("SAQLAIN_ACTOR_ID must be at most 120 characters.")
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
    plan_store = SQLitePlanStore(_path("MAUSBOT_PLAN_STORE_PATH", "mausbot-plans.sqlite3", root))
    lease_seconds = int(os.environ.get("SAQLAIN_WORKER_LEASE_SECONDS", "3600"))
    adapters = {}

    if _enabled("MAUSBOT_OPENCODE_ENABLED"):
        base_url = os.environ.get("MAUSBOT_OPENCODE_BASE_URL", "http://127.0.0.1:4096")
        workspace = _required("MAUSBOT_OPENCODE_WORKSPACE_DIR")
        model = _json_env("MAUSBOT_OPENCODE_MODEL_JSON", None, dict)
        if not isinstance(model, dict) or set(model) != {"providerID", "modelID"}:
            raise ValueError("MAUSBOT_OPENCODE_MODEL_JSON must contain providerID and modelID.")
        local_providers = {
            item.strip() for item in os.environ.get(
                "MAUSBOT_OPENCODE_LOCAL_PROVIDER_IDS", "ollama,lmstudio,vllm,llamacpp"
            ).split(",") if item.strip()
        }
        if model.get("providerID") not in local_providers:
            raise ValueError("OpenCode accepts only explicitly allowlisted local model providers.")
        adapter = OpenCodeHTTPAdapter(
            base_url, workspace, agent=os.environ.get("MAUSBOT_OPENCODE_AGENT") or None,
            model=model, password=os.environ.get("MAUSBOT_OPENCODE_PASSWORD") or None,
            timeout_seconds=int(os.environ.get("MAUSBOT_OPENCODE_TIMEOUT_SECONDS", "900")),
        )
        adapters["opencode"] = OpenCodeQueueAdapter(adapter, approvals, lease_seconds=lease_seconds)
        _register(agents, registry, actor_id, agent_id="opencode", name="OpenCode",
                  description="Coding and repository agent", worker_protocol="opencode-http",
                  registry_adapter="opencode", registry_protocol="http_server_adapter",
                  capabilities=["coding", "repository", "terminal"], endpoint=base_url)

    if _enabled("MAUSBOT_HERMES_ENABLED"):
        workspace = _required("MAUSBOT_HERMES_WORKSPACE_DIR")
        model = _required("MAUSBOT_HERMES_MODEL")
        provider = os.environ.get("MAUSBOT_HERMES_PROVIDER", "custom").strip()
        base_url = os.environ.get("MAUSBOT_HERMES_BASE_URL") or None
        toolsets = [item.strip() for item in os.environ.get("MAUSBOT_HERMES_TOOLSETS", "").split(",") if item.strip()]
        env_allowlist = tuple(item.strip() for item in os.environ.get("MAUSBOT_HERMES_ENV_ALLOWLIST", "").split(",") if item.strip()) or None
        adapter = HermesCLIAdapter(
            workspace, model, executable=os.environ.get("MAUSBOT_HERMES_EXECUTABLE", "hermes"),
            provider=provider, base_url=base_url,
            api_key=os.environ.get("MAUSBOT_HERMES_API_KEY") or None,
            toolsets=toolsets, max_turns=int(os.environ.get("MAUSBOT_HERMES_MAX_TURNS", "40")),
            timeout_seconds=int(os.environ.get("MAUSBOT_HERMES_TIMEOUT_SECONDS", "1800")),
            env_allowlist=env_allowlist,
        )
        adapters["hermes"] = HermesQueueAdapter(adapter, approvals, lease_seconds=lease_seconds)
        _register(agents, registry, actor_id, agent_id="hermes", name="Hermes Agent",
                  description="General local AI agent", worker_protocol="hermes-cli",
                  registry_adapter="hermes", registry_protocol="cli_adapter",
                  capabilities=["general", "coding", "tools"])

    if _enabled("MAUSBOT_AIDER_ENABLED"):
        workspace = _required("MAUSBOT_AIDER_WORKSPACE_DIR")
        model = _required("MAUSBOT_AIDER_MODEL")
        endpoint = os.environ.get("MAUSBOT_AIDER_BASE_URL", "http://127.0.0.1:8000/v1").strip()
        adapter = AiderCLIAdapter(
            workspace, model, endpoint, executable=os.environ.get("MAUSBOT_AIDER_EXECUTABLE", "aider"),
            api_key=os.environ.get("MAUSBOT_AIDER_API_KEY") or None,
            timeout_seconds=int(os.environ.get("MAUSBOT_AIDER_TIMEOUT_SECONDS", "1800")),
        )
        adapters["aider"] = AiderQueueAdapter(adapter, approvals, lease_seconds=lease_seconds)
        _register(agents, registry, actor_id, agent_id="aider", name="Aider",
                  description="Local coding agent", worker_protocol="aider-cli",
                  registry_adapter="aider", registry_protocol="cli_adapter",
                  capabilities=["coding", "code_review", "refactor", "testing"])

    if _enabled("MAUSBOT_OPENCLAW_ENABLED"):
        base_url = os.environ.get("MAUSBOT_OPENCLAW_BASE_URL", "http://127.0.0.1:18789/v1").strip()
        token = _required("MAUSBOT_OPENCLAW_API_TOKEN")
        agent_id = _required("MAUSBOT_OPENCLAW_AGENT_ID")
        model = os.environ.get("MAUSBOT_OPENCLAW_MODEL", f"openclaw/{agent_id}").strip()
        adapter = OpenClawHTTPAdapter(
            base_url, token, agent_id=agent_id, model=model,
            timeout_seconds=int(os.environ.get("MAUSBOT_OPENCLAW_TIMEOUT_SECONDS", "900")),
        )
        adapters["openclaw"] = OpenClawQueueAdapter(adapter, approvals, lease_seconds=lease_seconds)
        _register(agents, registry, actor_id, agent_id="openclaw", name="OpenClaw",
                  description="General-purpose agent runtime", worker_protocol="openclaw-gateway",
                  registry_adapter="openclaw-http", registry_protocol="openai_compatible_http",
                  capabilities=["general", "coding", "browser", "research", "tools", "multimodal"])

    if _enabled("MAUSBOT_OPENHANDS_ENABLED"):
        workspace = _required("MAUSBOT_OPENHANDS_WORKSPACE_DIR")
        model = _required("MAUSBOT_OPENHANDS_MODEL")
        endpoint = os.environ.get("MAUSBOT_OPENHANDS_BASE_URL", "http://127.0.0.1:8000/v1").strip()
        adapter = OpenHandsCLIAdapter(
            workspace, model, endpoint,
            executable=os.environ.get("MAUSBOT_OPENHANDS_EXECUTABLE", "openhands"),
            api_key=os.environ.get("MAUSBOT_OPENHANDS_API_KEY") or None,
            timeout_seconds=int(os.environ.get("MAUSBOT_OPENHANDS_TIMEOUT_SECONDS", "1800")),
        )
        adapters["openhands"] = OpenHandsQueueAdapter(adapter, approvals, lease_seconds=lease_seconds)
        _register(agents, registry, actor_id, agent_id="openhands", name="OpenHands",
                  description="Autonomous coding agent", worker_protocol="openhands-cli",
                  registry_adapter="openhands-cli", registry_protocol="cli_adapter",
                  capabilities=["general", "coding", "code_review", "refactor", "testing", "tools"])

    if _enabled("MAUSBOT_MCP_AGENT_ENABLED"):
        agent_id = _required("MAUSBOT_MCP_AGENT_ID")
        name = _required("MAUSBOT_MCP_AGENT_NAME")
        command = _required("MAUSBOT_MCP_SERVER_COMMAND")
        tool_name = _required("MAUSBOT_MCP_TOOL_NAME")
        args = _json_env("MAUSBOT_MCP_SERVER_ARGS_JSON", [], list)
        static_arguments = _json_env("MAUSBOT_MCP_STATIC_ARGUMENTS_JSON", {}, dict)
        server_env = _json_env("MAUSBOT_MCP_SERVER_ENV_JSON", {}, dict)
        capabilities = _json_env("MAUSBOT_MCP_CAPABILITIES_JSON", ["general"], list)
        if not capabilities or any(not isinstance(item, str) or not item.strip() for item in capabilities):
            raise ValueError("MAUSBOT_MCP_CAPABILITIES_JSON must be a non-empty string list.")
        adapter = MCPToolAgentAdapter(
            command, args, tool_name,
            prompt_argument=os.environ.get("MAUSBOT_MCP_PROMPT_ARGUMENT", "prompt"),
            static_arguments=static_arguments, server_env=server_env,
            timeout_seconds=int(os.environ.get("MAUSBOT_MCP_TIMEOUT_SECONDS", "1800")),
            max_output_bytes=int(os.environ.get("MAUSBOT_MCP_MAX_OUTPUT_BYTES", "8000000")),
            max_protocol_line_bytes=int(os.environ.get("MAUSBOT_MCP_MAX_LINE_BYTES", "1000000")),
            protocol_version=os.environ.get("MAUSBOT_MCP_PROTOCOL_VERSION", "2025-06-18"),
        )
        adapters[agent_id] = MCPAgentQueueAdapter(adapter, approvals, agent_id, lease_seconds=lease_seconds)
        _register(agents, registry, actor_id, agent_id=agent_id, name=name,
                  description=os.environ.get("MAUSBOT_MCP_AGENT_ROLE", "External MCP agent"),
                  worker_protocol="mcp-stdio", registry_adapter="mcp_stdio",
                  registry_protocol="mcp-stdio", capabilities=capabilities)

    if not adapters:
        raise ValueError("No MausBot agents are enabled. Enable at least one reviewed agent worker.")

    worker_id = os.environ.get("SAQLAIN_WORKER_ID", socket.gethostname() or "mausbot-multi-agent-worker")
    worker = Worker(queue, agents, adapters, worker_id, lease_seconds=lease_seconds,
                    tasks=tasks, mausbot_plan_store=plan_store, owner_id=actor_id)
    return WorkerSupervisor(
        worker,
        idle_poll_seconds=float(os.environ.get("SAQLAIN_WORKER_IDLE_POLL_SECONDS", "2")),
    )
