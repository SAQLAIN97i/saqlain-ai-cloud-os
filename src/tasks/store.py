"""Persistent task records and a lease-based worker queue.

Atomic file replacement protects individual writes. The in-process lock does
not coordinate multiple OS processes; use a transactional database before
running multiple independent worker processes.
"""
from __future__ import annotations

import json
import os
import tempfile
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional


VALID_STATUSES = {"queued", "running", "waiting_approval", "completed", "failed", "cancelled"}
MAX_TITLE_LENGTH = 160
MAX_DESCRIPTION_LENGTH = 4000
MAX_LEASE_SECONDS = 3600
MAX_ATTEMPTS = 10


def _now_dt() -> datetime:
    return datetime.now(timezone.utc)


def _now() -> str:
    return _now_dt().isoformat()


def _parse_time(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


class TaskStore:
    """Thread-safe JSON task store with lease-based queue operations."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self._lock = threading.RLock()

    def _read_all(self) -> List[Dict[str, Any]]:
        if not self.path.exists():
            return []
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise RuntimeError("Task store is unreadable; refusing to overwrite it.") from exc
        if not isinstance(data, list) or any(not isinstance(item, dict) for item in data):
            raise RuntimeError("Task store has an invalid format; refusing to overwrite it.")
        return data

    def _write_all(self, tasks: List[Dict[str, Any]]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, temp_name = tempfile.mkstemp(prefix=".tasks-", suffix=".tmp", dir=str(self.path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(tasks, handle, ensure_ascii=False, indent=2)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_name, self.path)
        finally:
            try:
                os.unlink(temp_name)
            except FileNotFoundError:
                pass

    def list_tasks(self, owner_id: str | None = None) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._read_all()
            return rows if owner_id is None else [row for row in rows if row.get("owner_id", "system:legacy") == owner_id]

    def create_task(self, title: str, description: str = "", owner_id: str = "system:legacy") -> Dict[str, Any]:
        title = title.strip() if isinstance(title, str) else ""
        description = description.strip() if isinstance(description, str) else ""
        if not isinstance(owner_id, str) or not owner_id.strip() or len(owner_id) > 120:
            raise ValueError("A valid task owner is required.")
        if not title or len(title) > MAX_TITLE_LENGTH:
            raise ValueError(f"Title must contain 1–{MAX_TITLE_LENGTH} characters.")
        if len(description) > MAX_DESCRIPTION_LENGTH:
            raise ValueError(f"Description must be at most {MAX_DESCRIPTION_LENGTH} characters.")
        with self._lock:
            tasks = self._read_all()
            task = {
                "id": str(uuid.uuid4()), "owner_id": owner_id.strip(), "title": title, "description": description,
                "status": "queued", "assigned_agent_id": None,
                "attempts": 0, "max_attempts": 3, "lease_owner": None,
                "lease_expires_at": None, "last_error": None,
                "created_at": _now(), "updated_at": _now(),
            }
            tasks.append(task)
            self._write_all(tasks)
            return task

    def get_task(self, task_id: str, owner_id: str | None = None) -> Optional[Dict[str, Any]]:
        with self._lock:
            return next((task for task in self._read_all() if task.get("id") == task_id and
                         (owner_id is None or task.get("owner_id", "system:legacy") == owner_id)), None)

    def update_status(self, task_id: str, status: str, owner_id: str | None = None) -> Optional[Dict[str, Any]]:
        if status not in VALID_STATUSES:
            raise ValueError("Unsupported task status.")
        with self._lock:
            tasks = self._read_all()
            for task in tasks:
                if task.get("id") == task_id and (owner_id is None or task.get("owner_id", "system:legacy") == owner_id):
                    task["status"] = status
                    task["updated_at"] = _now()
                    if status != "running":
                        task["lease_owner"] = None
                        task["lease_expires_at"] = None
                    self._write_all(tasks)
                    return task
            return None

    def assign_agent(self, task_id: str, agent_id: str, owner_id: str | None = None) -> Optional[Dict[str, Any]]:
        if not isinstance(agent_id, str) or not agent_id.strip() or len(agent_id) > 64:
            raise ValueError("A valid agent ID is required.")
        with self._lock:
            tasks = self._read_all()
            for task in tasks:
                if task.get("id") == task_id and (owner_id is None or task.get("owner_id", "system:legacy") == owner_id):
                    if task.get("status") != "queued":
                        raise ValueError("Only queued tasks can be assigned.")
                    task["assigned_agent_id"] = agent_id.strip()
                    task["updated_at"] = _now()
                    self._write_all(tasks)
                    return task
            return None

    def claim_next(self, worker_id: str, lease_seconds: int = 60,
                   max_attempts: int = 3) -> Optional[Dict[str, Any]]:
        if not isinstance(worker_id, str) or not worker_id.strip() or len(worker_id) > 120:
            raise ValueError("A valid worker ID is required.")
        if not isinstance(lease_seconds, int) or not 1 <= lease_seconds <= MAX_LEASE_SECONDS:
            raise ValueError(f"Lease must be between 1 and {MAX_LEASE_SECONDS} seconds.")
        if not isinstance(max_attempts, int) or not 1 <= max_attempts <= MAX_ATTEMPTS:
            raise ValueError(f"Max attempts must be between 1 and {MAX_ATTEMPTS}.")
        with self._lock:
            tasks = self._read_all()
            now = _now_dt()
            changed = False
            for task in tasks:
                if task.get("status") == "running":
                    try:
                        expired = not task.get("lease_expires_at") or _parse_time(task["lease_expires_at"]) <= now
                    except (TypeError, ValueError):
                        expired = True
                    if expired:
                        task["lease_owner"] = None
                        task["lease_expires_at"] = None
                        if int(task.get("attempts", 0)) >= int(task.get("max_attempts", max_attempts)):
                            task["status"] = "failed"
                            task["last_error"] = "worker_lease_expired_max_attempts"
                        else:
                            task["status"] = "queued"
                        task["updated_at"] = now.isoformat()
                        changed = True
            for task in tasks:
                if task.get("status") != "queued" or not task.get("assigned_agent_id"):
                    continue
                task["attempts"] = int(task.get("attempts", 0)) + 1
                task["max_attempts"] = max_attempts
                task["status"] = "running"
                task["lease_owner"] = worker_id.strip()
                task["lease_expires_at"] = (now + timedelta(seconds=lease_seconds)).isoformat()
                task["last_error"] = None
                task["updated_at"] = now.isoformat()
                self._write_all(tasks)
                return task
            if changed:
                self._write_all(tasks)
            return None

    def heartbeat(self, task_id: str, worker_id: str, lease_seconds: int = 60) -> Optional[Dict[str, Any]]:
        if not isinstance(lease_seconds, int) or not 1 <= lease_seconds <= MAX_LEASE_SECONDS:
            raise ValueError("Invalid lease duration.")
        with self._lock:
            tasks = self._read_all()
            now = _now_dt()
            for task in tasks:
                if task.get("id") != task_id:
                    continue
                if task.get("status") != "running" or task.get("lease_owner") != worker_id:
                    return None
                try:
                    if _parse_time(task["lease_expires_at"]) <= now:
                        return None
                except (KeyError, TypeError, ValueError):
                    return None
                task["lease_expires_at"] = (now + timedelta(seconds=lease_seconds)).isoformat()
                task["updated_at"] = now.isoformat()
                self._write_all(tasks)
                return task
            return None

    def finish(self, task_id: str, worker_id: str, success: bool,
               error: str | None = None) -> Optional[Dict[str, Any]]:
        if not isinstance(success, bool):
            raise ValueError("success must be boolean.")
        if error is not None and (not isinstance(error, str) or len(error) > 1000):
            raise ValueError("Error detail must be a string of at most 1000 characters.")
        with self._lock:
            tasks = self._read_all()
            now = _now_dt()
            for task in tasks:
                if task.get("id") != task_id:
                    continue
                if task.get("status") != "running" or task.get("lease_owner") != worker_id:
                    return None
                try:
                    if _parse_time(task["lease_expires_at"]) <= now:
                        return None
                except (KeyError, TypeError, ValueError):
                    return None
                if success:
                    task["status"] = "completed"
                    task["last_error"] = None
                elif int(task.get("attempts", 0)) < int(task.get("max_attempts", 3)):
                    task["status"] = "queued"
                    task["last_error"] = error or "worker_failed"
                else:
                    task["status"] = "failed"
                    task["last_error"] = error or "max_attempts_reached"
                task["lease_owner"] = None
                task["lease_expires_at"] = None
                task["updated_at"] = now.isoformat()
                self._write_all(tasks)
                return task
            return None
