"""Polling supervisor for the synchronous workspace worker.

The supervisor provides a controllable loop, idle backoff, basic health
counters and graceful stop. It does not daemonize, spawn processes, or install
itself as an operating-system service.
"""
from __future__ import annotations

import threading
import time
from datetime import datetime, timezone
from typing import Any

from src.jobs.worker import Worker


class WorkerSupervisor:
    def __init__(
        self,
        worker: Worker,
        idle_poll_seconds: float = 2.0,
        stop_event: threading.Event | None = None,
    ):
        if not isinstance(idle_poll_seconds, (int, float)) or not 0.05 <= idle_poll_seconds <= 300:
            raise ValueError("idle_poll_seconds must be between 0.05 and 300.")
        self.worker = worker
        self.idle_poll_seconds = float(idle_poll_seconds)
        self.stop_event = stop_event or threading.Event()
        self._lock = threading.Lock()
        self._stats: dict[str, Any] = {
            "state": "idle",
            "polls": 0,
            "jobs_seen": 0,
            "jobs_completed": 0,
            "jobs_requeued_or_failed": 0,
            "worker_errors": 0,
            "last_poll_at": None,
            "last_job_status": None,
        }

    def stop(self) -> None:
        """Request graceful shutdown; an active adapter is not forcibly killed."""
        self.stop_event.set()

    def health(self) -> dict[str, Any]:
        with self._lock:
            snapshot = dict(self._stats)
            snapshot["stop_requested"] = self.stop_event.is_set()
            return snapshot

    def run(self, max_jobs: int | None = None) -> dict[str, Any]:
        """Poll until stopped or max_jobs have been claimed and processed."""
        if max_jobs is not None and (
            not isinstance(max_jobs, int) or isinstance(max_jobs, bool) or max_jobs < 1
        ):
            raise ValueError("max_jobs must be a positive integer or None.")
        with self._lock:
            if self._stats["state"] == "running":
                raise RuntimeError("Supervisor is already running.")
            self._stats["state"] = "running"

        processed = 0
        try:
            while not self.stop_event.is_set():
                with self._lock:
                    self._stats["polls"] += 1
                    self._stats["last_poll_at"] = datetime.now(timezone.utc).isoformat()
                try:
                    outcome = self.worker.run_once()
                except Exception:
                    with self._lock:
                        self._stats["worker_errors"] += 1
                    self.stop_event.wait(self.idle_poll_seconds)
                    continue

                if outcome is None:
                    self.stop_event.wait(self.idle_poll_seconds)
                    continue

                processed += 1
                job = outcome.get("job") if isinstance(outcome, dict) else None
                status = job.get("status") if isinstance(job, dict) else None
                with self._lock:
                    self._stats["jobs_seen"] += 1
                    self._stats["last_job_status"] = status
                    if status == "completed":
                        self._stats["jobs_completed"] += 1
                    else:
                        self._stats["jobs_requeued_or_failed"] += 1
                if max_jobs is not None and processed >= max_jobs:
                    break
        finally:
            with self._lock:
                self._stats["state"] = "stopped"
        return self.health()
