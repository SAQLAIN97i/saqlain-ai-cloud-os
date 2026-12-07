"""MausBot's deterministic, provider-neutral agent and model control engine.

The engine plans and routes work. It never installs packages, executes shell
commands, downloads model weights, or contacts an endpoint unless a trusted
adapter is explicitly injected by the deployment.
"""
from __future__ import annotations

import copy
import json
import os
import re
import sqlite3
import tempfile
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Protocol

from .models import OpenAICompatibleChatAdapter
from urllib.parse import urlsplit


_ID = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,95}$")
_CAPABILITY = re.compile(r"^[a-z][a-z0-9_.:-]{0,63}$")
_LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1", "llama", "localai"}
_AGENT_STATES = {"planned", "configured", "online", "offline", "error"}
_DATA_POLICIES = {"local", "remote"}
_CLASSIFICATIONS = {"public", "internal", "private"}
_RISKS = {"read", "write", "external", "privileged"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _required_text(value: Any, field: str, limit: int = 200) -> str:
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > limit:
        raise ValueError(f"{field} must be a non-empty string of at most {limit} characters.")
    return value.strip()


def _capabilities(values: Any) -> list[str]:
    if not isinstance(values, (list, tuple, set)) or not values:
        raise ValueError("At least one capability is required.")
    result = sorted(set(values))
    if any(not isinstance(item, str) or not _CAPABILITY.fullmatch(item) for item in result):
        raise ValueError("Capabilities must be lowercase identifiers.")
    if len(result) > 100:
        raise ValueError("At most 100 capabilities may be registered.")
    return result


def _endpoint(value: str | None, data_policy: str) -> str | None:
    if value is None or value == "":
        return None
    if not isinstance(value, str) or len(value) > 2048:
        raise ValueError("endpoint must be a URL of at most 2048 characters.")
    parsed = urlsplit(value)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("endpoint must be an HTTP(S) URL without embedded credentials.")
    if data_policy == "local" and (parsed.scheme != "http" or parsed.hostname not in _LOCAL_HOSTS):
        raise ValueError("Local endpoints must use HTTP loopback or trusted in-network service addresses.")
    if data_policy == "remote" and parsed.scheme != "https":
        raise ValueError("Remote endpoints must use HTTPS.")
    return value.rstrip("/")


# Discoverable integration targets. These are metadata only: no upstream
# software is silently installed or assumed to be running.
AGENT_CATALOG = {
    "opencode": {"name": "OpenCode", "protocol": "http_server_adapter", "capabilities": ["coding", "repository", "terminal"], "execution": "deployment_adapter_required"},
    "openhands": {"name": "OpenHands", "protocol": "http_or_cli_adapter", "capabilities": ["coding", "repository", "browser"], "execution": "deployment_adapter_required"},
    "aider": {"name": "Aider", "protocol": "cli_adapter", "capabilities": ["coding", "repository"], "execution": "deployment_adapter_required"},
    "cline": {"name": "Cline", "protocol": "extension_or_api_adapter", "capabilities": ["coding", "browser", "tools"], "execution": "deployment_adapter_required"},
    "continue": {"name": "Continue", "protocol": "extension_or_api_adapter", "capabilities": ["coding", "models"], "execution": "deployment_adapter_required"},
    "hermes": {"name": "Hermes Agent", "protocol": "mcp_or_runtime_adapter", "capabilities": ["general", "browser", "coding", "tools", "multimodal"], "execution": "deployment_adapter_required"},
    "openclaw": {"name": "OpenClaw", "protocol": "gateway_adapter", "capabilities": ["general", "browser", "tools", "automation"], "execution": "deployment_adapter_required"},
}

MODEL_CATALOG = {
    "qwen": {"family": "Qwen", "capabilities": ["general", "coding", "vision", "multimodal"], "provider": "self_hosted_or_compatible"},
    "deepseek": {"family": "DeepSeek", "capabilities": ["general", "coding", "reasoning"], "provider": "self_hosted_or_compatible"},
    "llama": {"family": "Llama", "capabilities": ["general", "coding"], "provider": "self_hosted_or_compatible"},
    "mistral": {"family": "Mistral", "capabilities": ["general", "coding"], "provider": "self_hosted_or_compatible"},
    "gemma": {"family": "Gemma", "capabilities": ["general", "vision"], "provider": "self_hosted_or_compatible"},
    "qwen-vl": {"family": "Qwen-VL", "capabilities": ["vision", "documents"], "provider": "self_hosted_or_compatible"},
    "qwen-omni": {"family": "Qwen-Omni", "capabilities": ["vision", "audio", "video", "speech"], "provider": "self_hosted_or_compatible"},
    "qwen-asr": {"family": "Qwen-ASR", "capabilities": ["transcription", "speech"], "provider": "self_hosted_or_compatible"},
    "moss-tts": {"family": "MOSS-TTS", "capabilities": ["text_to_speech", "voice_cloning"], "provider": "self_hosted_or_compatible"},
    "flux": {"family": "FLUX", "capabilities": ["image_generation"], "provider": "comfyui"},
    "stable-diffusion": {"family": "Stable Diffusion", "capabilities": ["image_generation"], "provider": "comfyui"},
    "wan": {"family": "Wan", "capabilities": ["video_generation"], "provider": "self_hosted_or_compatible"},
    "hunyuan-video": {"family": "HunyuanVideo", "capabilities": ["video_generation"], "provider": "self_hosted_or_compatible"},
    "bge": {"family": "BGE", "capabilities": ["embeddings", "reranking"], "provider": "self_hosted_or_compatible"},
    "nomic": {"family": "Nomic", "capabilities": ["embeddings"], "provider": "self_hosted_or_compatible"},
}


class AgentAdapter(Protocol):
    def execute(self, payload: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        """Run one approved task and return JSON-compatible result metadata."""
        ...


class MausBotRegistry:
    """Atomic JSON registry for configured agents and model endpoints."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self._lock = threading.RLock()

    def _read(self) -> dict[str, list[dict[str, Any]]]:
        if not self.path.exists():
            return {"agents": [], "models": []}
        try:
            value = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise RuntimeError("MausBot registry is unreadable; refusing to overwrite it.") from exc
        if not isinstance(value, dict) or set(value) != {"agents", "models"}:
            raise RuntimeError("MausBot registry has an invalid format.")
        if any(not isinstance(value[key], list) or any(not isinstance(row, dict) for row in value[key]) for key in value):
            raise RuntimeError("MausBot registry collections are invalid.")
        return value

    def _write(self, value: dict[str, list[dict[str, Any]]]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(prefix=".mausbot-", suffix=".tmp", dir=str(self.path.parent))
        try:
            if os.name == "posix":
                os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(value, handle, ensure_ascii=False, indent=2)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(name, self.path)
            if os.name == "posix":
                os.chmod(self.path, 0o600)
        finally:
            try:
                os.unlink(name)
            except FileNotFoundError:
                pass

    def register_agent(
        self, agent_id: str, name: str, adapter: str, protocol: str,
        capabilities: list[str], *, owner_id: str = "system:default",
        state: str = "configured", enabled: bool = True,
        requires_approval: bool = False, priority: int = 100,
        endpoint: str | None = None,
    ) -> dict[str, Any]:
        agent_id = _required_text(agent_id, "agent_id", 96)
        if not _ID.fullmatch(agent_id):
            raise ValueError("agent_id must be a safe identifier.")
        name = _required_text(name, "name", 120)
        adapter = _required_text(adapter, "adapter", 80)
        protocol = _required_text(protocol, "protocol", 80)
        owner_id = _required_text(owner_id, "owner_id", 120)
        if state not in _AGENT_STATES:
            raise ValueError("Unsupported agent state.")
        if not isinstance(enabled, bool) or not isinstance(requires_approval, bool):
            raise ValueError("enabled and requires_approval must be booleans.")
        if not isinstance(priority, int) or isinstance(priority, bool) or not 0 <= priority <= 10000:
            raise ValueError("priority must be an integer from 0 to 10000.")
        caps = _capabilities(capabilities)
        endpoint = _endpoint(endpoint, "local") if endpoint else None
        with self._lock:
            data = self._read()
            if any(row["id"] == agent_id and row["owner_id"] == owner_id for row in data["agents"]):
                raise ValueError("Agent ID already exists for this owner.")
            row = {
                "id": agent_id, "owner_id": owner_id, "name": name,
                "adapter": adapter, "protocol": protocol, "capabilities": caps,
                "state": state, "enabled": enabled,
                "requires_approval": requires_approval, "priority": priority,
                "endpoint": endpoint, "created_at": _now(), "updated_at": _now(),
            }
            data["agents"].append(row)
            self._write(data)
            return row

    def register_model(
        self, model_id: str, provider: str, model_name: str,
        capabilities: list[str], *, owner_id: str = "system:default",
        data_policy: str = "local", endpoint: str | None = None,
        enabled: bool = True, priority: int = 100,
        context_window: int | None = None, license: str | None = None,
    ) -> dict[str, Any]:
        model_id = _required_text(model_id, "model_id", 96)
        if not _ID.fullmatch(model_id):
            raise ValueError("model_id must be a safe identifier.")
        provider = _required_text(provider, "provider", 80)
        model_name = _required_text(model_name, "model_name", 200)
        owner_id = _required_text(owner_id, "owner_id", 120)
        if data_policy not in _DATA_POLICIES:
            raise ValueError("data_policy must be local or remote.")
        endpoint = _endpoint(endpoint, data_policy)
        if data_policy == "remote" and endpoint is None:
            raise ValueError("Remote models require an explicit HTTPS endpoint.")
        if not isinstance(enabled, bool):
            raise ValueError("enabled must be a boolean.")
        if not isinstance(priority, int) or isinstance(priority, bool) or not 0 <= priority <= 10000:
            raise ValueError("priority must be an integer from 0 to 10000.")
        if context_window is not None and (not isinstance(context_window, int) or isinstance(context_window, bool) or not 1 <= context_window <= 10_000_000):
            raise ValueError("context_window must be a positive integer.")
        if license is not None:
            license = _required_text(license, "license", 100)
        caps = _capabilities(capabilities)
        with self._lock:
            data = self._read()
            if any(row["id"] == model_id and row["owner_id"] == owner_id for row in data["models"]):
                raise ValueError("Model ID already exists for this owner.")
            row = {
                "id": model_id, "owner_id": owner_id, "provider": provider,
                "model_name": model_name, "capabilities": caps,
                "data_policy": data_policy, "endpoint": endpoint,
                "enabled": enabled, "priority": priority,
                "context_window": context_window, "license": license,
                "created_at": _now(), "updated_at": _now(),
            }
            data["models"].append(row)
            self._write(data)
            return row

    def list_agents(self, owner_id: str = "system:default") -> list[dict[str, Any]]:
        with self._lock:
            return [row for row in self._read()["agents"] if row["owner_id"] == owner_id]

    def list_models(self, owner_id: str = "system:default") -> list[dict[str, Any]]:
        with self._lock:
            return [row for row in self._read()["models"] if row["owner_id"] == owner_id]

    def update_agent_state(self, agent_id: str, state: str, owner_id: str = "system:default") -> dict[str, Any] | None:
        if state not in _AGENT_STATES:
            raise ValueError("Unsupported agent state.")
        with self._lock:
            data = self._read()
            for row in data["agents"]:
                if row["id"] == agent_id and row["owner_id"] == owner_id:
                    row["state"] = state
                    row["updated_at"] = _now()
                    self._write(data)
                    return row
        return None


class MausBotRouter:
    """Select compatible agents and models using explicit capability/policy rules."""

    def __init__(self, registry: MausBotRegistry):
        self.registry = registry

    def select_agent(
        self, capabilities: set[str], owner_id: str,
        requested_agent: str | None = None,
    ) -> dict[str, Any]:
        candidates = [
            row for row in self.registry.list_agents(owner_id)
            if row["enabled"] and row["state"] in {"configured", "online"}
            and capabilities.issubset(set(row["capabilities"]))
            and (requested_agent is None or row["id"] == requested_agent)
        ]
        if not candidates:
            raise LookupError("No enabled, ready agent satisfies the requested capabilities.")
        return min(candidates, key=lambda row: (row["priority"], row["id"]))

    def select_model(
        self, capabilities: set[str], owner_id: str, *,
        allow_remote: bool = False, data_classification: str = "internal",
        requested_model: str | None = None,
        available_model_ids: set[str] | None = None,
    ) -> dict[str, Any]:
        if available_model_ids is not None and not isinstance(available_model_ids, set):
            raise ValueError("available_model_ids must be a set.")
        if data_classification not in _CLASSIFICATIONS:
            raise ValueError("Unsupported data classification.")
        if not isinstance(allow_remote, bool):
            raise ValueError("allow_remote must be a boolean consent flag.")
        candidates = [
            row for row in self.registry.list_models(owner_id)
            if row["enabled"] and capabilities.issubset(set(row["capabilities"]))
            and (requested_model is None or row["id"] == requested_model)
            and (available_model_ids is None or row["id"] in available_model_ids)
            and (
                row["data_policy"] == "local"
                or (allow_remote and data_classification != "private")
            )
        ]
        if not candidates:
            raise LookupError("No configured model satisfies the capability and data-policy requirements.")
        return min(candidates, key=lambda row: (row["priority"], row["id"]))


class SQLitePlanStore:
    """Durable owner-scoped plans with atomic single-use execution claims."""
    def __init__(self, path: str | Path):
        self.path = str(path)
        self._uri = self.path == ":memory:"
        self._dsn = f"file:mausbot-plans-{uuid.uuid4().hex}?mode=memory&cache=shared" if self._uri else self.path
        self._anchor = sqlite3.connect(self._dsn, uri=True) if self._uri else None
        if not self._uri:
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS mausbot_plans (
                plan_id TEXT PRIMARY KEY, owner_id TEXT NOT NULL, plan_json TEXT NOT NULL,
                status TEXT NOT NULL CHECK(status IN ('planned','running','completed','failed')),
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL, error TEXT)""")
            db.execute("CREATE INDEX IF NOT EXISTS mausbot_plans_owner_idx ON mausbot_plans(owner_id, created_at)")
    def _connect(self):
        db = sqlite3.connect(self._dsn, timeout=10, uri=self._uri)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA busy_timeout=10000")
        if not self._uri:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA synchronous=FULL")
        return db
    @staticmethod
    def _serialize(plan):
        try:
            return json.dumps(plan, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        except (TypeError, ValueError) as exc:
            raise ValueError("Plan must contain only JSON-compatible values.") from exc
    def issue(self, plan):
        self.issue_many([plan])

    def issue_many(self, plans):
        if not isinstance(plans, list) or not plans:
            raise ValueError("At least one plan is required.")
        rows = []
        now = _now()
        for plan in plans:
            if not isinstance(plan, dict) or not isinstance(plan.get("plan_id"), str):
                raise ValueError("A valid plan envelope is required.")
            owner_id = _required_text(plan.get("owner_id"), "owner_id", 120)
            rows.append((plan["plan_id"], owner_id, self._serialize(plan), now, now))
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.executemany(
                "INSERT INTO mausbot_plans(plan_id,owner_id,plan_json,status,created_at,updated_at) VALUES(?,?,?,'planned',?,?)",
                rows,
            )
            db.commit()
    def get(self, plan_id, owner_id):
        with self._connect() as db:
            row = db.execute("SELECT plan_json,status FROM mausbot_plans WHERE plan_id=? AND owner_id=?",
                             (plan_id, owner_id)).fetchone()
        if row is None:
            return None
        plan = json.loads(row["plan_json"])
        plan["store_status"] = row["status"]
        return plan
    def claim(self, plan):
        if not isinstance(plan, dict):
            return False
        plan_id, owner_id = plan.get("plan_id"), plan.get("owner_id")
        if not isinstance(plan_id, str) or not isinstance(owner_id, str):
            return False
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            changed = db.execute("UPDATE mausbot_plans SET status='running',updated_at=? WHERE plan_id=? AND owner_id=? AND plan_json=? AND status='planned'",
                                 (_now(), plan_id, owner_id, self._serialize(plan))).rowcount
            db.commit()
        return changed == 1
    def finish(self, plan_id, owner_id, success, error=None):
        if not isinstance(success, bool):
            raise ValueError("success must be boolean.")
        if error is not None and (not isinstance(error, str) or len(error) > 1000):
            raise ValueError("error must be at most 1000 characters.")
        with self._connect() as db:
            changed = db.execute("UPDATE mausbot_plans SET status=?,error=?,updated_at=? WHERE plan_id=? AND owner_id=? AND status='running'",
                                 ("completed" if success else "failed", error, _now(), plan_id, owner_id)).rowcount
        return changed == 1


class MausBotCoordinator:
    """Plan and execute work through deployment-injected trusted adapters."""

    def __init__(
        self, registry: MausBotRegistry,
        adapters: dict[str, AgentAdapter] | None = None,
        approval_verifier: Callable[[dict[str, Any]], bool] | None = None,
        model_adapters: dict[str, Any] | None = None,
        plan_store: SQLitePlanStore | None = None,
    ):
        if adapters is not None and not isinstance(adapters, dict):
            raise ValueError("adapters must be a dictionary.")
        if approval_verifier is not None and not callable(approval_verifier):
            raise ValueError("approval_verifier must be callable.")
        if model_adapters is not None and not isinstance(model_adapters, dict):
            raise ValueError("model_adapters must be a dictionary.")
        self.registry = registry
        self.router = MausBotRouter(registry)
        self.adapters = dict(adapters or {})
        self.approval_verifier = approval_verifier
        self.model_adapters = dict(model_adapters or {})
        if plan_store is not None and not isinstance(plan_store, SQLitePlanStore):
            raise ValueError("plan_store must be a SQLitePlanStore.")
        self.plan_store = plan_store or SQLitePlanStore(":memory:")

    def _build_plan(
        self, task: str, required_capabilities: list[str], *,
        owner_id: str = "system:default",
        requested_agent: str | None = None,
        model_capabilities: list[str] | None = None,
        requested_model: str | None = None,
        allow_remote: bool = False,
        data_classification: str = "internal",
        risk: str = "read",
    ) -> dict[str, Any]:
        task = _required_text(task, "task", 12000)
        owner_id = _required_text(owner_id, "owner_id", 120)
        if data_classification not in _CLASSIFICATIONS:
            raise ValueError("Unsupported data classification.")
        if not isinstance(allow_remote, bool):
            raise ValueError("allow_remote must be a boolean consent flag.")
        caps = set(_capabilities(required_capabilities))
        if risk not in _RISKS:
            raise ValueError("risk must be read, write, external or privileged.")
        agent = self.router.select_agent(caps, owner_id, requested_agent)
        model = None
        if model_capabilities:
            model = self.router.select_model(
                set(_capabilities(model_capabilities)), owner_id,
                allow_remote=allow_remote, data_classification=data_classification,
                requested_model=requested_model,
            )
        approval_required = agent["requires_approval"] or risk in {"write", "external", "privileged"}
        return {
            "plan_id": str(uuid.uuid4()),
            "owner_id": owner_id,
            "task": task,
            "required_capabilities": sorted(caps),
            "agent": {"id": agent["id"], "name": agent["name"], "adapter": agent["adapter"], "protocol": agent["protocol"]},
            "model": None if model is None else {
                "id": model["id"], "provider": model["provider"],
                "model_name": model["model_name"], "data_policy": model["data_policy"],
            },
            "approval_required": approval_required,
            "approval_status": "pending" if approval_required else "not_required",
            "data_classification": data_classification,
            "created_at": _now(),
            "execution_status": "planned",
        }

    def plan(
        self, task: str, required_capabilities: list[str], *,
        owner_id: str = "system:default",
        requested_agent: str | None = None,
        model_capabilities: list[str] | None = None,
        requested_model: str | None = None,
        allow_remote: bool = False,
        data_classification: str = "internal",
        risk: str = "read",
    ) -> dict[str, Any]:
        plan = self._build_plan(
            task, required_capabilities, owner_id=owner_id,
            requested_agent=requested_agent, model_capabilities=model_capabilities,
            requested_model=requested_model, allow_remote=allow_remote,
            data_classification=data_classification, risk=risk,
        )
        self.plan_store.issue(plan)
        return plan

    def plan_workflow(
        self, task: str, steps: list[dict[str, Any]], *,
        owner_id: str = "system:default", allow_remote: bool = False,
        data_classification: str = "internal",
    ) -> dict[str, Any]:
        """Build and persist a bounded dependency-aware workflow without executing it."""
        task = _required_text(task, "task", 12000)
        owner_id = _required_text(owner_id, "owner_id", 120)
        if not isinstance(allow_remote, bool):
            raise ValueError("allow_remote must be a boolean consent flag.")
        if data_classification not in _CLASSIFICATIONS:
            raise ValueError("Unsupported data classification.")
        if not isinstance(steps, list) or not 1 <= len(steps) <= 12:
            raise ValueError("A workflow must contain between 1 and 12 steps.")
        parsed: dict[str, dict[str, Any]] = {}
        allowed = {"id", "task", "required_capabilities", "depends_on", "requested_agent",
                   "model_capabilities", "requested_model", "risk"}
        for raw in steps:
            if not isinstance(raw, dict) or set(raw) - allowed:
                raise ValueError("Each workflow step must be an object with only supported fields.")
            step_id = _required_text(raw.get("id"), "step id", 64)
            if not _ID.fullmatch(step_id) or step_id in parsed:
                raise ValueError("Workflow step IDs must be unique safe identifiers.")
            dependencies = raw.get("depends_on", [])
            if not isinstance(dependencies, list) or any(not isinstance(item, str) for item in dependencies):
                raise ValueError("depends_on must be a list of step IDs.")
            if len(set(dependencies)) != len(dependencies) or step_id in dependencies:
                raise ValueError("Workflow dependencies must be unique and cannot reference the same step.")
            parsed[step_id] = {**raw, "id": step_id, "depends_on": dependencies}
        for step_id, raw in parsed.items():
            if any(dep not in parsed for dep in raw["depends_on"]):
                raise ValueError(f"Workflow step {step_id} references an unknown dependency.")
        ordered: list[dict[str, Any]] = []
        completed: set[str] = set()
        remaining = dict(parsed)
        while remaining:
            ready = [step_id for step_id, raw in remaining.items()
                     if set(raw["depends_on"]).issubset(completed)]
            if not ready:
                raise ValueError("Workflow dependencies contain a cycle.")
            for step_id in ready:
                ordered.append(remaining.pop(step_id))
                completed.add(step_id)

        child_plans = []
        workflow_steps = []
        for raw in ordered:
            child = self._build_plan(
                raw.get("task"), raw.get("required_capabilities"),
                owner_id=owner_id, requested_agent=raw.get("requested_agent"),
                model_capabilities=raw.get("model_capabilities"),
                requested_model=raw.get("requested_model"), allow_remote=allow_remote,
                data_classification=data_classification, risk=raw.get("risk", "read"),
            )
            child_plans.append(child)
            workflow_steps.append({
                "step_id": raw["id"], "depends_on": list(raw["depends_on"]), "plan": child,
            })
        workflow = {
            "plan_id": str(uuid.uuid4()), "owner_id": owner_id, "kind": "workflow",
            "task": task, "steps": workflow_steps,
            "approval_required": any(item["plan"]["approval_required"] for item in workflow_steps),
            "created_at": _now(), "execution_status": "planned",
        }
        self.plan_store.issue_many([*child_plans, workflow])
        return workflow

    def complete_with_model(
        self, messages: list[dict[str, str]], required_capabilities: list[str], *,
        owner_id: str = "system:default", requested_model: str | None = None,
        allow_remote: bool = False, data_classification: str = "internal",
        temperature: float = 0.2, max_tokens: int = 2048,
    ) -> dict[str, Any]:
        """Generate a text response using a capability-compatible registered model."""
        available_model_ids = set(self.model_adapters)
        available_model_ids.update(
            row["id"] for row in self.registry.list_models(owner_id)
            if row.get("data_policy") == "local" and row.get("endpoint")
        )
        model = self.router.select_model(
            set(_capabilities(required_capabilities)), owner_id,
            allow_remote=allow_remote, data_classification=data_classification,
            requested_model=requested_model, available_model_ids=available_model_ids,
        )
        adapter = self.model_adapters.get(model["id"])
        if adapter is None and model["data_policy"] == "local" and model.get("endpoint"):
            adapter = OpenAICompatibleChatAdapter(
                model["endpoint"], model["model_name"], data_policy="local",
            )
            self.model_adapters[model["id"]] = adapter
        if adapter is None or not callable(getattr(adapter, "complete", None)):
            raise LookupError("No trusted inference adapter is configured for the selected model.")
        result = adapter.complete(
            messages, allow_remote=allow_remote,
            data_classification=data_classification,
            temperature=temperature, max_tokens=max_tokens,
        )
        if not isinstance(result, dict):
            raise TypeError("Model adapters must return a dictionary.")
        return {
            "model_id": model["id"], "provider": model["provider"],
            "data_policy": model["data_policy"], **result,
        }

    def execute(
        self, plan: dict[str, Any], payload: dict[str, Any], *,
        context: dict[str, Any] | None = None,
        _approval_already_checked: bool = False,
    ) -> dict[str, Any]:
        if not isinstance(plan, dict) or not isinstance(payload, dict):
            raise ValueError("plan and payload must be objects.")
        if context is not None and not isinstance(context, dict):
            raise ValueError("context must be an object.")
        plan_id = plan.get("plan_id")
        owner_id = plan.get("owner_id")
        stored = self.plan_store.get(plan_id, owner_id) if isinstance(plan_id, str) and isinstance(owner_id, str) else None
        if stored is None:
            raise ValueError("Plan was not issued by this coordinator or does not belong to this owner.")
        stored.pop("store_status", None)
        if plan != stored:
            raise ValueError("Plan was modified after it was issued.")
        if plan.get("execution_status") != "planned":
            raise ValueError("Only a newly planned task can be executed.")
        if plan.get("approval_required") and not _approval_already_checked:
            if self.approval_verifier is None or self.approval_verifier(copy.deepcopy(plan)) is not True:
                return {"status": "waiting_approval", "plan_id": plan_id}
        agent_id = (plan.get("agent") or {}).get("id")
        agent = next((row for row in self.registry.list_agents(plan.get("owner_id", "")) if row["id"] == agent_id), None)
        if agent is None or not agent["enabled"] or agent["state"] not in {"configured", "online"}:
            return {"status": "agent_unavailable", "plan_id": plan.get("plan_id")}
        adapter = self.adapters.get(agent["adapter"])
        if adapter is None:
            return {"status": "adapter_unavailable", "plan_id": plan.get("plan_id"), "adapter": agent["adapter"]}
        # Caller context may add non-authoritative metadata, but it must never
        # override identity, routing or data-policy fields derived from the
        # immutable plan. Keep trusted fields authoritative at the adapter edge.
        execution_context = dict(context or {})
        execution_context.update({
            "plan_id": plan["plan_id"], "owner_id": plan["owner_id"],
            "agent_id": agent_id, "model": plan.get("model"),
            "data_classification": plan.get("data_classification"),
        })
        # Claim atomically before crossing the adapter boundary.
        if not self.plan_store.claim(plan):
            raise ValueError("Plan is already running, completed, failed, or was replayed.")
        try:
            result = adapter.execute(dict(payload), execution_context)
            if not isinstance(result, dict):
                raise TypeError("Agent adapters must return a dictionary.")
        except Exception as exc:
            self.plan_store.finish(plan_id, owner_id, False, str(exc)[:1000])
            raise
        self.plan_store.finish(plan_id, owner_id, True)
        return {"status": "completed", "plan_id": plan["plan_id"], "agent_id": agent_id, "result": result}

    def execute_workflow(
        self, workflow: dict[str, Any], payloads: dict[str, dict[str, Any]] | None = None,
        context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Execute a persisted workflow in dependency order and aggregate child results."""
        if not isinstance(workflow, dict):
            raise ValueError("workflow must be an object.")
        owner_id, workflow_id = workflow.get("owner_id"), workflow.get("plan_id")
        stored = self.plan_store.get(workflow_id, owner_id) if isinstance(workflow_id, str) and isinstance(owner_id, str) else None
        if stored is None:
            raise ValueError("Workflow was not issued by this coordinator or does not belong to this owner.")
        stored.pop("store_status", None)
        if workflow != stored or workflow.get("kind") != "workflow":
            raise ValueError("Workflow was modified after it was issued.")
        if workflow.get("execution_status") != "planned":
            raise ValueError("Only a newly planned workflow can be executed.")
        steps = workflow.get("steps")
        if not isinstance(steps, list) or not steps:
            raise ValueError("Workflow contains no executable steps.")
        payloads = {} if payloads is None else payloads
        context = {} if context is None else context
        if not isinstance(payloads, dict) or not isinstance(context, dict):
            raise ValueError("payloads and context must be objects.")
        step_ids = {step.get("step_id") for step in steps if isinstance(step, dict)}
        if len(step_ids) != len(steps) or any(key not in step_ids for key in payloads):
            raise ValueError("Workflow payloads must reference known step IDs.")

        # Preflight every child before any side effect: owner, immutable plan,
        # approval, worker readiness and adapter availability.
        for step in steps:
            child = step.get("plan")
            if not isinstance(child, dict) or child.get("owner_id") != owner_id:
                raise ValueError("Workflow child plan owner mismatch.")
            child_stored = self.plan_store.get(child.get("plan_id"), owner_id)
            if child_stored is None:
                raise ValueError("Workflow child plan is missing from durable storage.")
            child_stored.pop("store_status", None)
            if child != child_stored:
                raise ValueError("Workflow child plan was modified.")
            if child.get("execution_status") != "planned":
                raise ValueError("Workflow child plan is not new.")
            if child.get("approval_required"):
                if self.approval_verifier is None or self.approval_verifier(copy.deepcopy(child)) is not True:
                    return {"status": "waiting_approval", "plan_id": workflow_id, "step_id": step["step_id"]}
            agent_id = (child.get("agent") or {}).get("id")
            agent = next((row for row in self.registry.list_agents(owner_id) if row["id"] == agent_id), None)
            if agent is None or not agent["enabled"] or agent["state"] not in {"configured", "online"}:
                return {"status": "agent_unavailable", "plan_id": workflow_id, "step_id": step["step_id"]}
            if self.adapters.get(agent["adapter"]) is None:
                return {"status": "adapter_unavailable", "plan_id": workflow_id, "step_id": step["step_id"], "adapter": agent["adapter"]}

        if not self.plan_store.claim(workflow):
            raise ValueError("Workflow is already running, completed, failed, or was replayed.")
        results: dict[str, dict[str, Any]] = {}
        try:
            for step in steps:
                step_id = step["step_id"]
                dependencies = step.get("depends_on", [])
                if any(dep not in results for dep in dependencies):
                    raise ValueError("Workflow steps are not in dependency order.")
                dependency_results = {dep: results[dep] for dep in dependencies}
                child = step["plan"]
                child_payload = payloads.get(step_id, {"prompt": child["task"]})
                if not isinstance(child_payload, dict):
                    raise ValueError("Each workflow step payload must be an object.")
                child_context = {
                    **context, "workflow_id": workflow_id, "step_id": step_id,
                    "dependency_results": dependency_results,
                }
                result = self.execute(child, child_payload, context=child_context, _approval_already_checked=True)
                if result.get("status") != "completed":
                    self.plan_store.finish(workflow_id, owner_id, False, result.get("status", "child_failed"))
                    return {"status": "partial" if results else result.get("status", "failed"),
                            "plan_id": workflow_id, "results": results,
                            "failed_step": step_id, "failure": result}
                results[step_id] = result
        except Exception as exc:
            self.plan_store.finish(workflow_id, owner_id, False, str(exc)[:1000])
            raise
        self.plan_store.finish(workflow_id, owner_id, True)
        return {"status": "completed", "plan_id": workflow_id, "results": results}
