"""Transactional SQLite-backed worker queue.

SQLite serializes claim transactions with BEGIN IMMEDIATE. This supports
multiple worker processes sharing one local database file; it is not a
distributed queue across hosts or a substitute for external side-effect
idempotency.
"""
from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any


MAX_LEASE_SECONDS = 3600
MAX_ATTEMPTS = 10
MAX_PAYLOAD_BYTES = 65536
MAX_RESULT_BYTES = 1048576


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _stamp(value: datetime) -> str:
    return value.isoformat()


def _record(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    result = dict(row)
    result["payload"] = json.loads(result["payload_json"])
    del result["payload_json"]
    result_json = result.pop("result_json", None)
    result["result"] = json.loads(result_json) if result_json is not None else None
    return result


class SQLiteJobQueue:
    """Durable queue with atomic claims, owner-checked leases and retries."""

    def __init__(self, path: str | Path, busy_timeout_ms: int = 5000):
        self.path = str(path)
        self.busy_timeout_ms = busy_timeout_ms
        if not isinstance(busy_timeout_ms, int) or not 1 <= busy_timeout_ms <= 60000:
            raise ValueError("busy_timeout_ms must be between 1 and 60000.")
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("""
                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY,
                    owner_id TEXT NOT NULL DEFAULT 'system:legacy',
                    task_id TEXT NOT NULL,
                    agent_id TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    result_json TEXT,
                    status TEXT NOT NULL CHECK(status IN ('queued','running','completed','failed','cancelled')),
                    attempts INTEGER NOT NULL DEFAULT 0,
                    max_attempts INTEGER NOT NULL,
                    lease_owner TEXT,
                    lease_expires_at TEXT,
                    last_error TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
            """)
            columns = {row["name"] for row in db.execute("PRAGMA table_info(jobs)").fetchall()}
            if "owner_id" not in columns:
                db.execute("ALTER TABLE jobs ADD COLUMN owner_id TEXT NOT NULL DEFAULT 'system:legacy'")
            if "result_json" not in columns:
                db.execute("ALTER TABLE jobs ADD COLUMN result_json TEXT")
            db.execute("CREATE INDEX IF NOT EXISTS jobs_owner_idx ON jobs(owner_id, created_at)")
            db.execute("CREATE INDEX IF NOT EXISTS jobs_claim_idx ON jobs(status, created_at)")
            db.execute("CREATE INDEX IF NOT EXISTS jobs_task_idx ON jobs(task_id)")
            db.execute("DROP INDEX IF EXISTS jobs_one_active_per_task")
            db.execute("CREATE UNIQUE INDEX IF NOT EXISTS jobs_one_active_per_owner_task ON jobs(owner_id, task_id) WHERE status IN ('queued','running')")

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=self.busy_timeout_ms / 1000)
        db.row_factory = sqlite3.Row
        db.execute(f"PRAGMA busy_timeout={self.busy_timeout_ms}")
        if self.path != ":memory:":
            db.execute("PRAGMA synchronous=FULL")
        return db

    def enqueue(self, task_id: str, agent_id: str, payload: dict[str, Any],
                max_attempts: int = 3, owner_id: str = "system:legacy") -> dict[str, Any]:
        if not isinstance(task_id, str) or not task_id.strip() or len(task_id) > 128:
            raise ValueError("A valid task_id is required.")
        if not isinstance(owner_id, str) or not owner_id.strip() or len(owner_id) > 120:
            raise ValueError("A valid owner_id is required.")
        if not isinstance(agent_id, str) or not agent_id.strip() or len(agent_id) > 64:
            raise ValueError("A valid agent_id is required.")
        if not isinstance(payload, dict):
            raise ValueError("payload must be an object.")
        if not isinstance(max_attempts, int) or not 1 <= max_attempts <= MAX_ATTEMPTS:
            raise ValueError(f"max_attempts must be between 1 and {MAX_ATTEMPTS}.")
        try:
            payload_json = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        except (TypeError, ValueError) as exc:
            raise ValueError("payload must be JSON serializable.") from exc
        if len(payload_json.encode("utf-8")) > MAX_PAYLOAD_BYTES:
            raise ValueError("payload is too large.")
        now = _stamp(_now())
        job_id = str(uuid.uuid4())
        with self._connect() as db:
            try:
                db.execute("""INSERT INTO jobs
                    (id,owner_id,task_id,agent_id,payload_json,status,attempts,max_attempts,
                     lease_owner,lease_expires_at,last_error,created_at,updated_at)
                    VALUES (?,?,?,?,?, 'queued',0,?,NULL,NULL,NULL,?,?)""",
                    (job_id, owner_id.strip(), task_id.strip(), agent_id.strip(), payload_json, max_attempts, now, now))
                row = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
            except sqlite3.IntegrityError:
                row = db.execute("""SELECT * FROM jobs WHERE owner_id=? AND task_id=?
                    AND status IN ('queued','running') ORDER BY created_at LIMIT 1""",
                    (owner_id.strip(), task_id.strip())).fetchone()
                if row is None:
                    raise
        return _record(row)

    def get(self, job_id: str, owner_id: str | None = None) -> dict[str, Any] | None:
        with self._connect() as db:
            if owner_id is None:
                row = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
            else:
                row = db.execute("SELECT * FROM jobs WHERE id=? AND owner_id=?", (job_id, owner_id)).fetchone()
            return _record(row)

    def list_jobs(self, status: str | None = None, limit: int = 100, owner_id: str | None = None) -> list[dict[str, Any]]:
        if not isinstance(limit, int) or not 1 <= limit <= 500:
            raise ValueError("limit must be between 1 and 500.")
        if status is not None and status not in {"queued", "running", "completed", "failed", "cancelled"}:
            raise ValueError("Unsupported job status.")
        with self._connect() as db:
            clauses = []
            params: list[Any] = []
            if status is not None:
                clauses.append("status=?")
                params.append(status)
            if owner_id is not None:
                clauses.append("owner_id=?")
                params.append(owner_id)
            where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
            rows = db.execute("SELECT * FROM jobs" + where + " ORDER BY created_at,id LIMIT ?",
                              (*params, limit)).fetchall()
        return [_record(row) for row in rows]


    def monitoring_snapshot(self, recent_limit: int = 10, owner_id: str | None = None) -> dict[str, Any]:
        """Return aggregate queue counts and redacted recent job metadata."""
        if not isinstance(recent_limit, int) or isinstance(recent_limit, bool) or not 1 <= recent_limit <= 50:
            raise ValueError("recent_limit must be between 1 and 50.")
        statuses = ("queued", "running", "completed", "failed", "cancelled")
        with self._connect() as db:
            if owner_id is None:
                rows = db.execute("SELECT status, COUNT(*) AS count FROM jobs GROUP BY status").fetchall()
            else:
                rows = db.execute("SELECT status, COUNT(*) AS count FROM jobs WHERE owner_id=? GROUP BY status", (owner_id,)).fetchall()
            counts = {status: 0 for status in statuses}
            counts.update({row["status"]: row["count"] for row in rows})
            if owner_id is None:
                recent = db.execute("""SELECT id,owner_id,task_id,agent_id,status,attempts,
                    max_attempts,last_error,created_at,updated_at
                    FROM jobs ORDER BY updated_at DESC,id DESC LIMIT ?""", (recent_limit,)).fetchall()
            else:
                recent = db.execute("""SELECT id,owner_id,task_id,agent_id,status,attempts,
                    max_attempts,last_error,created_at,updated_at
                    FROM jobs WHERE owner_id=? ORDER BY updated_at DESC,id DESC LIMIT ?""",
                    (owner_id, recent_limit)).fetchall()
        return {
            "counts": counts,
            "total": sum(counts.values()),
            "recent": [dict(row) for row in recent],
        }

    def _recover_expired(
        self, db: sqlite3.Connection, now: str, owner_id: str | None = None
    ) -> None:
        query = """UPDATE jobs SET
            status=CASE WHEN attempts >= max_attempts THEN 'failed' ELSE 'queued' END,
            lease_owner=NULL, lease_expires_at=NULL,
            last_error='worker_lease_expired', updated_at=?
            WHERE status='running' AND (lease_expires_at IS NULL OR lease_expires_at <= ?)"""
        params: list[Any] = [now, now]
        if owner_id is not None:
            query += " AND owner_id=?"
            params.append(owner_id.strip())
        db.execute(query, params)

    def claim_next(
        self, worker_id: str, lease_seconds: int = 60,
        agent_ids: set[str] | None = None,
        owner_id: str | None = None,
    ) -> dict[str, Any] | None:
        if not isinstance(worker_id, str) or not worker_id.strip() or len(worker_id) > 120:
            raise ValueError("A valid worker_id is required.")
        if not isinstance(lease_seconds, int) or not 1 <= lease_seconds <= MAX_LEASE_SECONDS:
            raise ValueError(f"lease_seconds must be between 1 and {MAX_LEASE_SECONDS}.")
        if agent_ids is not None and (
            not isinstance(agent_ids, set)
            or any(not isinstance(item, str) or not item.strip() or len(item) > 64 for item in agent_ids)
        ):
            raise ValueError("agent_ids must be a set of non-empty agent IDs or None.")
        if owner_id is not None and (
            not isinstance(owner_id, str) or not owner_id.strip() or len(owner_id) > 120
        ):
            raise ValueError("owner_id must be a non-empty string of at most 120 characters.")
        if agent_ids is not None and not agent_ids:
            return None
        now_dt = _now()
        now = _stamp(now_dt)
        expiry = _stamp(now_dt + timedelta(seconds=lease_seconds))
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            self._recover_expired(db, now, owner_id=owner_id)
            clauses = ["status='queued'"]
            params: list[Any] = []
            if owner_id is not None:
                clauses.append("owner_id=?")
                params.append(owner_id.strip())
            if agent_ids is not None:
                allowed = sorted(agent_ids)
                placeholders = ",".join("?" for _ in allowed)
                clauses.append(f"agent_id IN ({placeholders})")
                params.extend(allowed)
            row = db.execute(
                "SELECT id FROM jobs WHERE " + " AND ".join(clauses) +
                " ORDER BY created_at,id LIMIT 1",
                params,
            ).fetchone()
            if row is None:
                db.commit()
                return None
            job_id = row["id"]
            changed = db.execute("""UPDATE jobs SET status='running', attempts=attempts+1,
                lease_owner=?, lease_expires_at=?, last_error=NULL, updated_at=?
                WHERE id=? AND status='queued'""",
                (worker_id.strip(), expiry, now, job_id)).rowcount
            if changed != 1:
                db.rollback()
                return None
            claimed = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
            db.commit()
        return _record(claimed)

    def heartbeat(self, job_id: str, worker_id: str, lease_seconds: int = 60) -> dict[str, Any] | None:
        if not isinstance(lease_seconds, int) or not 1 <= lease_seconds <= MAX_LEASE_SECONDS:
            raise ValueError("Invalid lease duration.")
        now_dt = _now()
        now, expiry = _stamp(now_dt), _stamp(now_dt + timedelta(seconds=lease_seconds))
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            changed = db.execute("""UPDATE jobs SET lease_expires_at=?,updated_at=?
                WHERE id=? AND status='running' AND lease_owner=? AND lease_expires_at>?""",
                (expiry, now, job_id, worker_id, now)).rowcount
            row = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone() if changed else None
            db.commit()
        return _record(row)

    def finish(self, job_id: str, worker_id: str, success: bool,
               error: str | None = None, result: dict[str, Any] | None = None) -> dict[str, Any] | None:
        if not isinstance(success, bool):
            raise ValueError("success must be boolean.")
        if error is not None and (not isinstance(error, str) or len(error) > 1000):
            raise ValueError("error must be at most 1000 characters.")
        if result is not None and not isinstance(result, dict):
            raise ValueError("result must be an object or None.")
        result_json = None
        if success and result is not None:
            try:
                result_json = json.dumps(result, ensure_ascii=False, separators=(",", ":"))
            except (TypeError, ValueError) as exc:
                raise ValueError("result must be JSON serializable.") from exc
            if len(result_json.encode("utf-8")) > MAX_RESULT_BYTES:
                raise ValueError("result is too large.")
        now = _stamp(_now())
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("""SELECT * FROM jobs WHERE id=? AND status='running'
                AND lease_owner=? AND lease_expires_at>?""", (job_id, worker_id, now)).fetchone()
            if row is None:
                db.commit()
                return None
            if success:
                status, last_error = "completed", None
            elif row["attempts"] < row["max_attempts"]:
                status, last_error = "queued", error or "worker_failed"
            else:
                status, last_error = "failed", error or "max_attempts_reached"
            db.execute("""UPDATE jobs SET status=?,last_error=?,result_json=?,lease_owner=NULL,
                lease_expires_at=NULL,updated_at=? WHERE id=?""",
                (status, last_error, result_json if success else None, now, job_id))
            updated = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
            db.commit()
        return _record(updated)

    def cancel(self, job_id: str) -> dict[str, Any] | None:
        now = _stamp(_now())
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            changed = db.execute("""UPDATE jobs SET status='cancelled',lease_owner=NULL,
                lease_expires_at=NULL,updated_at=? WHERE id=? AND status='queued'""",
                (now, job_id)).rowcount
            row = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone() if changed else None
            db.commit()
        return _record(row)
