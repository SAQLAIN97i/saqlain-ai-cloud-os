"""Persistent approval records. This module records decisions; it executes no actions."""
from __future__ import annotations

import json
import os
import tempfile
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

VALID_DECISIONS = {"approved", "rejected"}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime) -> str:
    return value.isoformat()


class ApprovalStore:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self._lock = threading.RLock()

    def _read(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        try:
            rows = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise RuntimeError("Approval store is unreadable; refusing to overwrite it.") from exc
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            raise RuntimeError("Approval store has an invalid format.")
        return rows

    def _write(self, rows: list[dict[str, Any]]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(prefix=".approvals-", suffix=".tmp", dir=str(self.path.parent))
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

    def create(self, action: str, summary: str, requested_by: str, ttl_minutes: int = 30, owner_id: str = "system:legacy", metadata: dict[str, Any] | None = None) -> dict[str, Any]:
        fields = [action, summary, requested_by]
        if any(not isinstance(v, str) or not v.strip() for v in fields):
            raise ValueError("Action, summary and requester are required.")
        if not isinstance(owner_id, str) or not owner_id.strip() or len(owner_id) > 120:
            raise ValueError("A valid approval owner is required.")
        if len(action) > 80 or len(summary) > 1000 or len(requested_by) > 120:
            raise ValueError("Approval field exceeds its maximum length.")
        if metadata is not None:
            if not isinstance(metadata, dict) or len(json.dumps(metadata, ensure_ascii=False).encode("utf-8")) > 8000:
                raise ValueError("Approval metadata must be a JSON object of at most 8 KB.")
        if not isinstance(ttl_minutes, int) or not 1 <= ttl_minutes <= 10080:
            raise ValueError("Approval TTL must be between 1 and 10080 minutes.")
        now = _now()
        record = {"id": str(uuid.uuid4()), "owner_id": owner_id.strip(), "action": action.strip(), "summary": summary.strip(),
                  "requested_by": requested_by.strip(), "status": "pending",
                  "created_at": _iso(now), "expires_at": _iso(now + timedelta(minutes=ttl_minutes)),
                  "decided_at": None, "decided_by": None}
        if metadata is not None:
            record["metadata"] = dict(metadata)
        with self._lock:
            rows = self._read()
            rows.append(record)
            self._write(rows)
        return record

    def list_pending(self, owner_id: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._read()
            now = _now()
            changed = False
            for row in rows:
                if row.get("status") == "pending":
                    try:
                        expired = datetime.fromisoformat(row["expires_at"]) <= now
                    except (KeyError, TypeError, ValueError):
                        expired = True
                    if expired:
                        row["status"] = "expired"
                        row["decided_at"] = _iso(now)
                        row["decided_by"] = "system:expiry"
                        changed = True
            if changed:
                self._write(rows)
            return [row for row in rows if row.get("status") == "pending" and
                    (owner_id is None or row.get("owner_id", "system:legacy") == owner_id)]

    def get(self, approval_id: str, owner_id: str | None = None) -> dict[str, Any] | None:
        """Return one approval record, optionally constrained to its owner."""
        with self._lock:
            for row in self._read():
                if row.get("id") == approval_id and (
                    owner_id is None or row.get("owner_id", "system:legacy") == owner_id
                ):
                    return dict(row)
        return None

    def consume_approved(
        self, approval_id: str, *, owner_id: str,
        action: str, summary: str, consumed_by: str = "system:worker",
    ) -> dict[str, Any] | None:
        """Atomically consume one approved, owner-scoped, exactly-bound approval."""
        if not all(isinstance(value, str) and value.strip() for value in (
            approval_id, owner_id, action, summary, consumed_by
        )):
            raise ValueError("Approval consumption requires exact non-empty identifiers.")
        with self._lock:
            rows = self._read()
            for row in rows:
                if row.get("id") != approval_id or row.get("owner_id", "system:legacy") != owner_id:
                    continue
                if row.get("status") != "approved":
                    raise ValueError("Approval is not approved or has already been consumed.")
                if row.get("action") != action or row.get("summary") != summary:
                    raise ValueError("Approval does not authorize this exact action.")
                row["status"] = "consumed"
                row["consumed_at"] = _iso(_now())
                row["consumed_by"] = consumed_by[:120]
                self._write(rows)
                return dict(row)
        return None

    def decide(self, approval_id: str, decision: str, decided_by: str, owner_id: str | None = None) -> dict[str, Any] | None:
        if decision not in VALID_DECISIONS:
            raise ValueError("Decision must be approved or rejected.")
        if not isinstance(decided_by, str) or not decided_by.strip() or len(decided_by) > 120:
            raise ValueError("A valid decision-maker identifier is required.")
        with self._lock:
            rows = self._read()
            now = _now()
            for row in rows:
                if row.get("id") != approval_id or (owner_id is not None and row.get("owner_id", "system:legacy") != owner_id):
                    continue
                if row.get("status") != "pending":
                    raise ValueError("Approval is no longer pending.")
                try:
                    expired = datetime.fromisoformat(row["expires_at"]) <= now
                except (KeyError, TypeError, ValueError):
                    expired = True
                if expired:
                    row["status"] = "expired"
                    row["decided_at"] = _iso(now)
                    row["decided_by"] = "system:expiry"
                    self._write(rows)
                    raise ValueError("Approval has expired.")
                row["status"] = decision
                row["decided_at"] = _iso(now)
                row["decided_by"] = decided_by.strip()
                self._write(rows)
                return row
            return None
