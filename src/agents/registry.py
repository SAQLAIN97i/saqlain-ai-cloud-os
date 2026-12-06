"""Registry for configured specialist agent endpoints and health states.

This registry records configuration and observed status only; it launches nothing.
"""
from __future__ import annotations

import json
import os
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

VALID_STATES = {"planned", "configured", "online", "offline", "error"}


def now_utc() -> str:
    return datetime.now(timezone.utc).isoformat()


class AgentRegistry:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self._lock = threading.RLock()

    def _read(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        try:
            value = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise RuntimeError("Agent registry is unreadable; refusing to overwrite it.") from exc
        if not isinstance(value, list) or any(not isinstance(row, dict) for row in value):
            raise RuntimeError("Agent registry has an invalid format.")
        return value

    def _write(self, rows: list[dict[str, Any]]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(prefix=".agents-", suffix=".tmp", dir=str(self.path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(rows, handle, ensure_ascii=False, indent=2)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(name, self.path)
        finally:
            try:
                os.unlink(name)
            except FileNotFoundError:
                pass

    def list_agents(self, owner_id: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._read()
            if owner_id is None:
                return rows
            return [row for row in rows if row.get("owner_id", "system:legacy") == owner_id]

    def register(self, agent_id: str, name: str, role: str, protocol: str = "internal", owner_id: str = "system:legacy") -> dict[str, Any]:
        values = [agent_id, name, role, protocol]
        if any(not isinstance(v, str) or not v.strip() for v in values):
            raise ValueError("Agent ID, name, role and protocol are required strings.")
        if not isinstance(owner_id, str) or not owner_id.strip() or len(owner_id) > 120:
            raise ValueError("A valid agent owner is required.")
        if len(agent_id) > 64 or len(name) > 100 or len(role) > 160 or len(protocol) > 40:
            raise ValueError("One or more agent fields exceed their maximum length.")
        with self._lock:
            rows = self._read()
            if any(row.get("id") == agent_id and row.get("owner_id", "system:legacy") == owner_id.strip() for row in rows):
                raise ValueError("Agent ID already exists.")
            row = {"id": agent_id, "owner_id": owner_id.strip(), "name": name.strip(), "role": role.strip(),
                   "protocol": protocol.strip(), "state": "planned",
                   "last_health_check": None, "created_at": now_utc(), "updated_at": now_utc()}
            rows.append(row)
            self._write(rows)
            return row

    def update_state(self, agent_id: str, state: str, health_check_at: str | None = None, owner_id: str | None = None) -> dict[str, Any] | None:
        if state not in VALID_STATES:
            raise ValueError("Unsupported agent state.")
        with self._lock:
            rows = self._read()
            for row in rows:
                if row.get("id") == agent_id and (owner_id is None or row.get("owner_id", "system:legacy") == owner_id):
                    row["state"] = state
                    row["updated_at"] = now_utc()
                    if health_check_at is not None:
                        row["last_health_check"] = health_check_at
                    self._write(rows)
                    return row
            return None
