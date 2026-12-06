"""Constrained queue worker with explicitly injected specialist adapters.

This worker never executes shell commands, imports adapters dynamically, or
creates network/browser/model clients. The host must inject trusted adapters.
"""
from __future__ import annotations

from typing import Any, Callable, Protocol

from src.agents.registry import AgentRegistry
from src.jobs.sqlite_queue import SQLiteJobQueue
from src.tasks.store import TaskStore


class JobAdapter(Protocol):
    def execute(
        self, payload: dict[str, Any], heartbeat: Callable[[], bool]
    ) -> dict[str, Any]:
        """Execute one job and return JSON-compatible result metadata."""
        ...


class Worker:
    def __init__(
        self,
        queue: SQLiteJobQueue,
        agents: AgentRegistry,
        adapters: dict[str, JobAdapter],
        worker_id: str,
        lease_seconds: int = 60,
        tasks: TaskStore | None = None,
    ):
        if not isinstance(worker_id, str) or not worker_id.strip():
            raise ValueError("worker_id is required.")
        if not isinstance(adapters, dict):
            raise ValueError("adapters must be a dictionary.")
        self.queue = queue
        self.agents = agents
        self.adapters = adapters
        self.worker_id = worker_id.strip()
        self.lease_seconds = lease_seconds
        self.tasks = tasks

    def _sync_task(self, job: dict[str, Any] | None) -> None:
        """Mirror durable job state into its workspace task when configured."""
        if self.tasks is None or job is None:
            return
        mapping = {
            "queued": "queued",
            "running": "running",
            "completed": "completed",
            "failed": "failed",
            "cancelled": "cancelled",
        }
        status = mapping.get(job.get("status"))
        if status is None:
            return
        task = self.tasks.get_task(job.get("task_id", ""))
        if task is not None and task.get("status") != status:
            self.tasks.update_status(task["id"], status)

    def run_once(self) -> dict[str, Any] | None:
        """Claim and process at most one job; return None when queue is empty."""
        job = self.queue.claim_next(self.worker_id, self.lease_seconds, agent_ids=set(self.adapters))
        if job is None:
            return None
        # Built-in media jobs are created directly from owner-scoped storyboard
        # records and intentionally have no TaskStore row.
        is_builtin_media_job = job.get("agent_id") in {
            "video-renderer", "storyboard-image-generator"
        }
        if self.tasks is not None and not is_builtin_media_job:
            task = self.tasks.get_task(job["task_id"])
            if task is None:
                finished = self.queue.finish(job["id"], self.worker_id, False, "task_not_found")
                return {"job": finished or self.queue.get(job["id"]), "result": None}
            self.tasks.update_status(task["id"], "running")

        agent = next(
            (row for row in self.agents.list_agents(owner_id=job.get("owner_id", "system:legacy"))
             if row.get("id") == job.get("agent_id")),
            None,
        )
        adapter = self.adapters.get(job.get("agent_id"))
        # Reserved media adapters are trusted deployment-injected workers, not
        # user-configurable remote agents. Their readiness is established by
        # the worker factory injecting the adapter; other agents remain registry-gated.
        if (agent is None or agent.get("state") not in {"configured", "online"}) and not (
            job.get("agent_id") in {"video-renderer", "storyboard-image-generator"}
            and adapter is not None
        ):
            finished = self.queue.finish(
                job["id"], self.worker_id, False, "agent_not_ready"
            )
            self._sync_task(finished)
            return {"job": finished, "result": None}
        if adapter is None:
            finished = self.queue.finish(
                job["id"], self.worker_id, False, "agent_adapter_unavailable"
            )
            self._sync_task(finished)
            return {"job": finished, "result": None}

        def heartbeat() -> bool:
            return self.queue.heartbeat(
                job["id"], self.worker_id, self.lease_seconds
            ) is not None

        try:
            adapter_payload = dict(job["payload"])
            if job.get("agent_id") in {"video-renderer", "storyboard-image-generator"}:
                # Queue row ownership is authoritative; never trust payload owner data.
                adapter_payload["__job_owner_id"] = job.get("owner_id", "system:legacy")
            result = adapter.execute(adapter_payload, heartbeat)
            if not isinstance(result, dict):
                raise TypeError("Adapter result must be a dictionary.")
            # Refuse to acknowledge if the lease was lost during execution.
            finished = self.queue.finish(job["id"], self.worker_id, True)
            if finished is None:
                current = self.queue.get(job["id"])
                self._sync_task(current)
                return {"job": current, "result": result, "lease_lost": True}
            self._sync_task(finished)
            return {"job": finished, "result": result}
        except Exception as exc:
            finished = self.queue.finish(
                job["id"], self.worker_id, False,
                f"adapter_error:{type(exc).__name__}",
            )
            current = finished or self.queue.get(job["id"])
            self._sync_task(current)
            return {"job": current, "result": None, "error": "adapter_execution_failed"}
