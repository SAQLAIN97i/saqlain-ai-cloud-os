"""Approval-gated, lease-aware bridges for trusted agent runtimes."""
from __future__ import annotations

import re

import threading
from typing import Any, Callable

from src.approvals.store import ApprovalStore
from .hermes import HermesCLIAdapter
from .aider import AiderCLIAdapter
from .openclaw import OpenClawHTTPAdapter
from .openhands import OpenHandsCLIAdapter
from .mcp_agent import MCPToolAgentAdapter
from .opencode import OpenCodeHTTPAdapter


class ApprovedAgentQueueAdapter:
    """Consume one exact task approval and maintain its queue lease during execution."""

    def __init__(
        self, adapter: Any, approval_store: ApprovalStore, agent_id: str,
        lease_seconds: int = 3600,
        heartbeat_interval_seconds: float | None = None,
    ):
        if not callable(getattr(adapter, "execute", None)):
            raise TypeError("adapter must implement execute(payload, context).")
        if not isinstance(approval_store, ApprovalStore):
            raise TypeError("approval_store must be an ApprovalStore.")
        if not isinstance(agent_id, str) or not agent_id.strip():
            raise ValueError("agent_id is required.")
        if not isinstance(lease_seconds, int) or isinstance(lease_seconds, bool) or not 30 <= lease_seconds <= 3600:
            raise ValueError("lease_seconds must be between 30 and 3600.")
        interval = heartbeat_interval_seconds if heartbeat_interval_seconds is not None else min(30.0, lease_seconds / 3)
        if not isinstance(interval, (int, float)) or isinstance(interval, bool) or not 0.1 <= interval < lease_seconds:
            raise ValueError("heartbeat interval must be positive and shorter than the lease.")
        self.adapter = adapter
        self.approval_store = approval_store
        self.agent_id = agent_id.strip()
        self.lease_seconds = lease_seconds
        self.heartbeat_interval_seconds = float(interval)

    def execute(
        self, payload: dict[str, Any], heartbeat: Callable[[], bool]
    ) -> dict[str, Any]:
        if not isinstance(payload, dict) or not callable(heartbeat):
            raise ValueError("payload and heartbeat callback are required.")
        owner_id = payload.get("__job_owner_id")
        task_id = payload.get("task_id")
        approval_id = payload.get("approval_id")
        if not all(isinstance(value, str) and value.strip() for value in (owner_id, task_id, approval_id)):
            raise PermissionError(f"{self.agent_id} execution requires an owner-bound approval ID.")
        try:
            consumed = self.approval_store.consume_approved(
                approval_id, owner_id=owner_id, action="execute_task",
                summary=f"Execute task {task_id} with agent {self.agent_id}",
            )
        except ValueError as exc:
            raise PermissionError(f"{self.agent_id} execution approval is invalid or already consumed.") from exc
        if consumed is None:
            raise PermissionError(f"{self.agent_id} execution approval was not found for this owner.")

        stop = threading.Event()
        lease_lost = threading.Event()

        def maintain_lease():
            while not stop.wait(self.heartbeat_interval_seconds):
                try:
                    if not heartbeat():
                        lease_lost.set()
                        return
                except Exception:
                    lease_lost.set()
                    return

        thread = threading.Thread(target=maintain_lease, name=f"{self.agent_id}-lease-heartbeat", daemon=True)
        thread.start()
        try:
            result = self.adapter.execute(payload, {
                "lease_seconds": self.lease_seconds,
                "owner_id": owner_id, "task_id": task_id, "agent_id": self.agent_id,
            })
        finally:
            stop.set()
            thread.join(timeout=max(1.0, self.heartbeat_interval_seconds * 2))
        if lease_lost.is_set():
            raise RuntimeError(f"{self.agent_id} job lease was lost during execution.")
        if not isinstance(result, dict):
            raise TypeError("Agent adapters must return a dictionary.")
        return result


class OpenCodeQueueAdapter(ApprovedAgentQueueAdapter):
    """Queue bridge for the loopback-only OpenCode HTTP adapter."""

    def __init__(
        self, adapter: OpenCodeHTTPAdapter, approval_store: ApprovalStore,
        lease_seconds: int = 3600,
        heartbeat_interval_seconds: float | None = None,
    ):
        if not isinstance(adapter, OpenCodeHTTPAdapter):
            raise TypeError("adapter must be an OpenCodeHTTPAdapter.")
        super().__init__(adapter, approval_store, "opencode", lease_seconds, heartbeat_interval_seconds)


class HermesQueueAdapter(ApprovedAgentQueueAdapter):
    """Queue bridge for the local Hermes CLI adapter."""

    def __init__(
        self, adapter: HermesCLIAdapter, approval_store: ApprovalStore,
        lease_seconds: int = 3600,
        heartbeat_interval_seconds: float | None = None,
    ):
        if not isinstance(adapter, HermesCLIAdapter):
            raise TypeError("adapter must be a HermesCLIAdapter.")
        super().__init__(adapter, approval_store, "hermes", lease_seconds, heartbeat_interval_seconds)


class AiderQueueAdapter(ApprovedAgentQueueAdapter):
    """Queue bridge for the local Aider coding CLI adapter."""

    def __init__(
        self, adapter: AiderCLIAdapter, approval_store: ApprovalStore,
        lease_seconds: int = 3600,
        heartbeat_interval_seconds: float | None = None,
    ):
        if not isinstance(adapter, AiderCLIAdapter):
            raise TypeError("adapter must be an AiderCLIAdapter.")
        super().__init__(adapter, approval_store, "aider", lease_seconds, heartbeat_interval_seconds)


class OpenClawQueueAdapter(ApprovedAgentQueueAdapter):
    """Queue bridge for a trusted OpenClaw Gateway agent."""

    def __init__(
        self, adapter: OpenClawHTTPAdapter, approval_store: ApprovalStore,
        lease_seconds: int = 3600,
        heartbeat_interval_seconds: float | None = None,
    ):
        if not isinstance(adapter, OpenClawHTTPAdapter):
            raise TypeError("adapter must be an OpenClawHTTPAdapter.")
        super().__init__(adapter, approval_store, "openclaw", lease_seconds, heartbeat_interval_seconds)


class OpenHandsQueueAdapter(ApprovedAgentQueueAdapter):
    """Queue bridge for the local OpenHands CLI adapter."""

    def __init__(
        self, adapter: OpenHandsCLIAdapter, approval_store: ApprovalStore,
        lease_seconds: int = 3600,
        heartbeat_interval_seconds: float | None = None,
    ):
        if not isinstance(adapter, OpenHandsCLIAdapter):
            raise TypeError("adapter must be an OpenHandsCLIAdapter.")
        super().__init__(adapter, approval_store, "openhands", lease_seconds, heartbeat_interval_seconds)


class MCPAgentQueueAdapter(ApprovedAgentQueueAdapter):
    """Approval-gated queue bridge for a configured MCP stdio task tool."""

    def __init__(
        self, adapter: MCPToolAgentAdapter, approval_store: ApprovalStore,
        agent_id: str, lease_seconds: int = 3600,
        heartbeat_interval_seconds: float | None = None,
    ):
        if not isinstance(adapter, MCPToolAgentAdapter):
            raise TypeError("adapter must be an MCPToolAgentAdapter.")
        if not isinstance(agent_id, str) or not re.fullmatch(r"[a-z][a-z0-9_-]{1,63}", agent_id):
            raise ValueError("agent_id must be a lowercase safe identifier.")
        super().__init__(adapter, approval_store, agent_id, lease_seconds, heartbeat_interval_seconds)
