"""Safe task dispatch boundary.

Adapters are injected by the host application. This module contains no shell,
network, browser or model execution implementation.
"""
from __future__ import annotations

from typing import Any, Protocol

from src.agents.registry import AgentRegistry
from src.tasks.store import TaskStore


class AgentAdapter(Protocol):
    def dispatch(self, task: dict[str, Any]) -> dict[str, Any]:
        """Accept a task and return adapter metadata; must not mutate task storage."""
        ...


class DispatchError(RuntimeError):
    pass


class TaskDispatcher:
    """Validate and hand assigned tasks to explicitly injected adapters."""

    def __init__(
        self,
        tasks: TaskStore,
        agents: AgentRegistry,
        adapters: dict[str, AgentAdapter],
    ):
        self.tasks = tasks
        self.agents = agents
        self.adapters = adapters

    def dispatch(self, task_id: str) -> dict[str, Any]:
        task = self.tasks.get_task(task_id)
        if task is None:
            raise DispatchError("task_not_found")
        if task.get("status") != "queued":
            raise DispatchError("task_not_queued")
        agent_id = task.get("assigned_agent_id")
        if not isinstance(agent_id, str) or not agent_id:
            raise DispatchError("task_unassigned")

        agent = next((row for row in self.agents.list_agents()
                      if row.get("id") == agent_id), None)
        if agent is None:
            raise DispatchError("agent_not_registered")
        if agent.get("state") not in {"configured", "online"}:
            raise DispatchError("agent_not_ready")

        adapter = self.adapters.get(agent_id)
        if adapter is None:
            raise DispatchError("agent_adapter_unavailable")

        # Mark running only after all preflight checks pass.
        updated = self.tasks.update_status(task_id, "running")
        if updated is None:
            raise DispatchError("task_not_found")

        try:
            result = adapter.dispatch(dict(updated))
            if not isinstance(result, dict):
                raise TypeError("Agent adapter must return a dictionary.")
        except Exception as exc:
            self.tasks.update_status(task_id, "failed")
            raise DispatchError("agent_dispatch_failed") from exc

        return {
            "task": self.tasks.get_task(task_id),
            "agent_id": agent_id,
            "adapter_result": result,
        }
