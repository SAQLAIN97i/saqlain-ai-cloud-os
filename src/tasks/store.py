"""Small JSON-backed task store for the first workspace milestone.

This store manages task metadata only. It never executes commands or agents.
"""
from __future__ import annotations

import json
import os
import tempfile
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional


VALID_STATUSES = {"queued", "running", "waiting_approval", "completed", "failed", "cancelled"}
MAX_TITLE_LENGTH = 160
MAX_DESCRIPTION_LENGTH = 4000


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class TaskStore:
    """Thread-safe JSON task store with atomic file replacement."""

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

    def list_tasks(self) -> List[Dict[str, Any]]:
        with self._lock:
            return self._read_all()

    def create_task(self, title: str, description: str = "") -> Dict[str, Any]:
        title = title.strip() if isinstance(title, str) else ""
        description = description.strip() if isinstance(description, str) else ""
        if not title or len(title) > MAX_TITLE_LENGTH:
            raise ValueError(f"Title must contain 1–{MAX_TITLE_LENGTH} characters.")
        if len(description) > MAX_DESCRIPTION_LENGTH:
            raise ValueError(f"Description must be at most {MAX_DESCRIPTION_LENGTH} characters.")

        with self._lock:
            tasks = self._read_all()
            task = {
                "id": str(uuid.uuid4()),
                "title": title,
                "description": description,
                "status": "queued",
                "assigned_agent_id": None,
                "created_at": _now(),
                "updated_at": _now(),
            }
            tasks.append(task)
            self._write_all(tasks)
            return task

    def get_task(self, task_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            return next((task for task in self._read_all() if task.get("id") == task_id), None)

    def update_status(self, task_id: str, status: str) -> Optional[Dict[str, Any]]:
        if status not in VALID_STATUSES:
            raise ValueError("Unsupported task status.")
        with self._lock:
            tasks = self._read_all()
            for task in tasks:
                if task.get("id") == task_id:
                    task["status"] = status
                    task["updated_at"] = _now()
                    self._write_all(tasks)
                    return task
            return None

    def assign_agent(self, task_id: str, agent_id: str) -> Optional[Dict[str, Any]]:
        if not isinstance(agent_id, str) or not agent_id.strip() or len(agent_id) > 64:
            raise ValueError("A valid agent ID is required.")
        with self._lock:
            tasks = self._read_all()
            for task in tasks:
                if task.get("id") == task_id:
                    task["assigned_agent_id"] = agent_id.strip()
                    task["updated_at"] = _now()
                    self._write_all(tasks)
                    return task
            return None
