"""Constrained queue worker with explicitly injected specialist adapters.

This worker never executes shell commands, imports adapters dynamically, or
creates network/browser/model clients. The host must inject trusted adapters.
"""
from __future__ import annotations

from typing import Any, Callable, Protocol

from src.agents.registry import AgentRegistry
from src.jobs.sqlite_queue import SQLiteJobQueue
from src.tasks.store import TaskStore
from src.mausbot.control import SQLitePlanStore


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
        mausbot_plan_store: SQLitePlanStore | None = None,
        owner_id: str | None = None,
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
        if owner_id is not None and (
            not isinstance(owner_id, str) or not owner_id.strip() or len(owner_id) > 120
        ):
            raise ValueError("owner_id must be a non-empty string of at most 120 characters.")
        self.owner_id = owner_id.strip() if owner_id is not None else None
        self.tasks = tasks
        if mausbot_plan_store is not None and not isinstance(mausbot_plan_store, SQLitePlanStore):
            raise ValueError("mausbot_plan_store must be a SQLitePlanStore.")
        self.mausbot_plan_store = mausbot_plan_store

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
        owner_id = job.get("owner_id", "system:legacy")
        task = self.tasks.get_task(job.get("task_id", ""), owner_id=owner_id)
        if task is not None and task.get("status") != status:
            self.tasks.update_status(task["id"], status, owner_id=owner_id)

    def run_once(self) -> dict[str, Any] | None:
        """Claim and process at most one job; return None when queue is empty."""
        job = self.queue.claim_next(
            self.worker_id, self.lease_seconds, agent_ids=set(self.adapters),
            owner_id=self.owner_id,
        )
        if job is None:
            return None
        # Built-in media jobs are created directly from owner-scoped storyboard
        # records and intentionally have no TaskStore row.
        is_builtin_media_job = job.get("agent_id") in {
            "video-renderer", "storyboard-image-generator"
        }
        if self.tasks is not None and not is_builtin_media_job:
            owner_id = job.get("owner_id", "system:legacy")
            task = self.tasks.get_task(job["task_id"], owner_id=owner_id)
            if task is None:
                finished = self.queue.finish(job["id"], self.worker_id, False, "task_not_found")
                return {"job": finished or self.queue.get(job["id"]), "result": None}
            self.tasks.update_status(task["id"], "running", owner_id=owner_id)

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

        claimed_plan = None
        mausbot_plan_id = job.get("payload", {}).get("mausbot_plan_id")
        if mausbot_plan_id is not None:
            if not isinstance(mausbot_plan_id, str) or self.mausbot_plan_store is None:
                finished = self.queue.finish(job["id"], self.worker_id, False, "mausbot_plan_store_unavailable")
                self._sync_task(finished)
                return {"job": finished, "result": None}
            claimed_plan = self.mausbot_plan_store.get(mausbot_plan_id, job.get("owner_id", ""))
            if claimed_plan is None:
                finished = self.queue.finish(job["id"], self.worker_id, False, "mausbot_plan_not_found")
                self._sync_task(finished)
                return {"job": finished, "result": None}
            store_status = claimed_plan.pop("store_status", None)
            if store_status != "planned" or not self.mausbot_plan_store.claim(claimed_plan):
                finished = self.queue.finish(job["id"], self.worker_id, False, "mausbot_plan_already_claimed")
                self._sync_task(finished)
                return {"job": finished, "result": None}

        def heartbeat() -> bool:
            return self.queue.heartbeat(
                job["id"], self.worker_id, self.lease_seconds
            ) is not None

        try:
            adapter_payload = dict(job["payload"])
            # Queue row ownership is authoritative; never trust payload owner data.
            # Inject it for every trusted adapter so tenant-bound approvals can be checked.
            adapter_payload["__job_owner_id"] = job.get("owner_id", "system:legacy")
            result = adapter.execute(adapter_payload, heartbeat)
            if not isinstance(result, dict):
                raise TypeError("Adapter result must be a dictionary.")
            if claimed_plan is not None:
                self.mausbot_plan_store.finish(claimed_plan["plan_id"], claimed_plan["owner_id"], True)
            # Refuse to acknowledge if the lease was lost during execution.
            finished = self.queue.finish(job["id"], self.worker_id, True, result=result)
            if finished is None:
                current = self.queue.get(job["id"])
                self._sync_task(current)
                return {"job": current, "result": result, "lease_lost": True}
            self._sync_task(finished)
            return {"job": finished, "result": result}
        except Exception as exc:
            if claimed_plan is not None:
                self.mausbot_plan_store.finish(
                    claimed_plan["plan_id"], claimed_plan["owner_id"], False,
                    f"{type(exc).__name__}: {exc}"[:1000],
                )
            finished = self.queue.finish(
                job["id"], self.worker_id, False,
                f"adapter_error:{type(exc).__name__}",
            )
            current = finished or self.queue.get(job["id"])
            self._sync_task(current)
            return {"job": current, "result": None, "error": "adapter_execution_failed"}
