"""Authenticated WSGI endpoints for MausBot's registry and dry-run planner.

This API registers integration metadata, routes local model chat requests,
produces dry-run plans and creates approval-first task dispatch requests. It does
not launch agents or execute task plans.
"""
from __future__ import annotations

import hmac
import json
import re
from typing import Any, Callable

from src.auth.identity import TokenAuthenticator
from src.agents.dispatch import is_executable_agent
from .control import AGENT_CATALOG, MODEL_CATALOG, MausBotCoordinator, MausBotRegistry

MAX_BODY_BYTES = 16_384
MAX_CHAT_BODY_BYTES = 262_144
_AGENT_ID = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,95}$")


class MausBotHTTPAPI:
    def __init__(
        self, app: Callable, registry: MausBotRegistry, coordinator: MausBotCoordinator,
        api_token: str, authenticated_actor: str,
        token_authenticator: TokenAuthenticator | None = None,
        task_store=None, agent_registry=None, job_queue=None, approval_store=None,
    ):
        if not isinstance(api_token, str) or not api_token:
            raise ValueError("An API token is required.")
        if not isinstance(authenticated_actor, str) or not authenticated_actor.strip():
            raise ValueError("An authenticated actor is required.")
        self.app = app
        self.registry = registry
        self.coordinator = coordinator
        self.api_token = api_token
        self.authenticated_actor = authenticated_actor.strip()
        self.token_authenticator = token_authenticator
        self.task_store = task_store
        self.agent_registry = agent_registry
        self.job_queue = job_queue
        self.approval_store = approval_store

    @staticmethod
    def _respond(start_response, status: str, payload: dict[str, Any]):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        start_response(status, [
            ("Content-Type", "application/json; charset=utf-8"),
            ("Content-Length", str(len(body))),
            ("Cache-Control", "no-store"),
        ])
        return [body]

    @staticmethod
    def _payload(environ, max_bytes=MAX_BODY_BYTES):
        try:
            length = int(environ.get("CONTENT_LENGTH") or "0")
        except ValueError:
            return None, "invalid_content_length"
        if length < 0:
            return None, "invalid_content_length"
        if length > max_bytes:
            return None, "body_too_large"
        try:
            raw = environ["wsgi.input"].read(length)
            value = json.loads(raw.decode("utf-8"))
        except (KeyError, UnicodeDecodeError, json.JSONDecodeError):
            return None, "invalid_json"
        if not isinstance(value, dict):
            return None, "invalid_payload"
        return value, None

    def __call__(self, environ, start_response):
        path = environ.get("PATH_INFO", "/")
        if not path.startswith("/mausbot/"):
            return self.app(environ, start_response)

        supplied = environ.get("HTTP_AUTHORIZATION", "")
        actor = self.token_authenticator.authenticate(supplied) if self.token_authenticator else None
        if self.token_authenticator is not None:
            if actor is None:
                return self._respond(start_response, "401 Unauthorized", {"ok": False, "error": "unauthorized"})
            owner_id = actor.actor_id
        else:
            if not hmac.compare_digest(supplied, "Bearer " + self.api_token):
                return self._respond(start_response, "401 Unauthorized", {"ok": False, "error": "unauthorized"})
            owner_id = self.authenticated_actor

        method = environ.get("REQUEST_METHOD", "GET").upper()
        if method == "GET" and path == "/mausbot/catalog":
            return self._respond(start_response, "200 OK", {
                "ok": True, "agents": AGENT_CATALOG, "models": MODEL_CATALOG,
                "execution": "adapters must be explicitly installed and injected by the trusted worker",
            })
        if method == "GET" and path == "/mausbot/agents":
            return self._respond(start_response, "200 OK", {
                "ok": True, "agents": self.registry.list_agents(owner_id),
            })
        if method == "GET" and path == "/mausbot/models":
            return self._respond(start_response, "200 OK", {
                "ok": True, "models": self.registry.list_models(owner_id),
            })
        plan_match = re.fullmatch(r"/mausbot/plans/([0-9a-f-]{36})", path)
        if method == "GET" and plan_match:
            plan = self.coordinator.plan_store.get(plan_match.group(1), owner_id)
            if plan is None:
                return self._respond(start_response, "404 Not Found", {"ok": False, "error": "plan_not_found"})
            return self._respond(start_response, "200 OK", {"ok": True, "plan": plan})

        if method != "POST":
            return self._respond(start_response, "405 Method Not Allowed", {"ok": False, "error": "method_not_allowed"})
        payload, error = self._payload(environ, MAX_CHAT_BODY_BYTES if path in {"/mausbot/chat", "/mausbot/workflow/plan"} else MAX_BODY_BYTES)
        if error:
            status = "413 Payload Too Large" if error == "body_too_large" else "400 Bad Request"
            return self._respond(start_response, status, {"ok": False, "error": error})

        try:
            if path == "/mausbot/agents":
                state = payload.get("state", "planned")
                if state not in {"planned", "configured"}:
                    raise ValueError("Agents may only be registered as planned or configured; live health is worker-owned.")
                row = self.registry.register_agent(
                    payload.get("id"), payload.get("name"), payload.get("adapter"),
                    payload.get("protocol"), payload.get("capabilities"),
                    owner_id=owner_id, state=payload.get("state", "planned"),
                    enabled=payload.get("enabled", True),
                    requires_approval=payload.get("requires_approval", False),
                    priority=payload.get("priority", 100), endpoint=payload.get("endpoint"),
                )
                return self._respond(start_response, "201 Created", {"ok": True, "agent": row})
            if path == "/mausbot/models":
                row = self.registry.register_model(
                    payload.get("id"), payload.get("provider"), payload.get("model_name"),
                    payload.get("capabilities"), owner_id=owner_id,
                    data_policy=payload.get("data_policy", "local"),
                    endpoint=payload.get("endpoint"), enabled=payload.get("enabled", True),
                    priority=payload.get("priority", 100),
                    context_window=payload.get("context_window"), license=payload.get("license"),
                )
                return self._respond(start_response, "201 Created", {"ok": True, "model": row})
            if path == "/mausbot/dispatch":
                if any(store is None for store in (
                    self.task_store, self.agent_registry, self.job_queue, self.approval_store,
                )):
                    return self._respond(start_response, "503 Service Unavailable", {
                        "ok": False, "error": "dispatch_stores_unavailable",
                    })
                task_text = payload.get("task")
                title = payload.get("title")
                description = payload.get("description", task_text)
                if not isinstance(task_text, str) or not task_text.strip():
                    raise ValueError("task must be non-empty text.")
                if title is None:
                    title = task_text.strip().splitlines()[0][:160]
                if not isinstance(description, str) or not description.strip() or len(description) > 4000:
                    raise ValueError("description must contain 1 to 4000 characters.")
                plan = self.coordinator.plan(
                    task_text, payload.get("required_capabilities", ["general"]),
                    owner_id=owner_id, requested_agent=payload.get("requested_agent"),
                    model_capabilities=payload.get("model_capabilities"),
                    requested_model=payload.get("requested_model"),
                    allow_remote=payload.get("allow_remote", False),
                    data_classification=payload.get("data_classification", "internal"),
                    risk=payload.get("risk", "write"),
                )
                agent_id = plan["agent"]["id"]
                agent = next((
                    row for row in self.agent_registry.list_agents(owner_id=owner_id)
                    if row.get("id") == agent_id
                ), None)
                if agent is None or agent.get("state") not in {"configured", "online"}:
                    return self._respond(start_response, "409 Conflict", {
                        "ok": False, "error": "agent_worker_not_ready", "agent_id": agent_id,
                    })
                if not is_executable_agent(agent):
                    return self._respond(start_response, "501 Not Implemented", {
                        "ok": False, "error": "agent_dispatch_adapter_not_enabled",
                        "agent_id": agent_id,
                    })
                if not plan.get("approval_required"):
                    return self._respond(start_response, "409 Conflict", {
                        "ok": False, "error": "agent_approval_policy_missing",
                    })
                task_record = self.task_store.create_task(title, description, owner_id=owner_id)
                assigned = self.task_store.assign_agent(task_record["id"], agent_id, owner_id=owner_id)
                if assigned is None:
                    self.task_store.update_status(task_record["id"], "failed", owner_id=owner_id)
                    raise RuntimeError("Task assignment failed after task creation.")
                summary = f"Execute task {task_record['id']} with agent {agent_id}"
                try:
                    approval = self.approval_store.create(
                        "execute_task", summary, owner_id, owner_id=owner_id,
                        metadata={
                            "mausbot_plan_id": plan["plan_id"],
                            "task_id": task_record["id"],
                            "agent_id": agent_id,
                        },
                    )
                except (OSError, RuntimeError, ValueError):
                    self.task_store.update_status(task_record["id"], "failed", owner_id=owner_id)
                    raise
                self.task_store.update_status(task_record["id"], "waiting_approval", owner_id=owner_id)
                assigned = self.task_store.get_task(task_record["id"], owner_id=owner_id)
                return self._respond(start_response, "202 Accepted", {
                    "ok": True, "task": assigned, "plan": plan,
                    "approval": approval,
                    "next_step": "A human must approve this request, then POST /tasks/{task_id}/enqueue with the returned approval_id.",
                })
            if path == "/mausbot/chat":
                if "allow_remote" in payload and not isinstance(payload["allow_remote"], bool):
                    raise ValueError("allow_remote must be a boolean consent flag.")
                try:
                    result = self.coordinator.complete_with_model(
                        payload.get("messages"), payload.get("required_capabilities", ["general"]),
                        owner_id=owner_id, requested_model=payload.get("requested_model"),
                        allow_remote=payload.get("allow_remote", False),
                        data_classification=payload.get("data_classification", "internal"),
                        temperature=payload.get("temperature", 0.2),
                        max_tokens=payload.get("max_tokens", 2048),
                    )
                except RuntimeError as exc:
                    return self._respond(start_response, "502 Bad Gateway", {"ok": False, "error": "model_provider_unavailable", "detail": str(exc)})
                return self._respond(start_response, "200 OK", {"ok": True, "result": result})
            if path == "/mausbot/workflow/plan":
                if "allow_remote" in payload and not isinstance(payload["allow_remote"], bool):
                    raise ValueError("allow_remote must be a boolean consent flag.")
                workflow = self.coordinator.plan_workflow(
                    payload.get("task"), payload.get("steps"),
                    owner_id=owner_id, allow_remote=payload.get("allow_remote", False),
                    data_classification=payload.get("data_classification", "internal"),
                )
                return self._respond(start_response, "200 OK", {
                    "ok": True, "workflow": workflow,
                    "note": "Workflow plan only: no agent or model has been started or called.",
                })
            if path == "/mausbot/plan":
                if "allow_remote" in payload and not isinstance(payload["allow_remote"], bool):
                    raise ValueError("allow_remote must be a boolean consent flag.")
                plan = self.coordinator.plan(
                    payload.get("task"), payload.get("required_capabilities"),
                    owner_id=owner_id, requested_agent=payload.get("requested_agent"),
                    model_capabilities=payload.get("model_capabilities"),
                    requested_model=payload.get("requested_model"),
                    allow_remote=payload.get("allow_remote", False),
                    data_classification=payload.get("data_classification", "internal"),
                    risk=payload.get("risk", "read"),
                )
                return self._respond(start_response, "200 OK", {
                    "ok": True, "plan": plan,
                    "note": "Plan only: no agent or model has been started or called.",
                })
        except LookupError as exc:
            return self._respond(start_response, "409 Conflict", {"ok": False, "error": "no_compatible_provider", "detail": str(exc)})
        except PermissionError as exc:
            return self._respond(start_response, "403 Forbidden", {"ok": False, "error": "model_data_policy_denied", "detail": str(exc)})
        except RuntimeError as exc:
            return self._respond(start_response, "503 Service Unavailable", {"ok": False, "error": "dependency_unavailable", "detail": str(exc)})
        except (TypeError, ValueError) as exc:
            return self._respond(start_response, "400 Bad Request", {"ok": False, "error": "invalid_request", "detail": str(exc)})

        return self._respond(start_response, "404 Not Found", {"ok": False, "error": "not_found"})
