"""Owner-scoped persistent workspace memory.

This stores explicit project/workspace notes, not hidden model memory.
"""
from __future__ import annotations

import json
import os
import tempfile
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


MAX_CONTENT_LENGTH = 8000
MAX_TITLE_LENGTH = 160
MAX_CATEGORY_LENGTH = 40


class MemoryStore:
    """Atomic JSON memory store with owner-scoped CRUD and bounded search."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self._lock = threading.RLock()

    def _read(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        try:
            rows = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise RuntimeError("Memory store is unreadable; refusing to overwrite it.") from exc
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            raise RuntimeError("Memory store has an invalid format; refusing to overwrite it.")
        return rows

    def _write(self, rows: list[dict[str, Any]]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(prefix=".memory-", suffix=".tmp", dir=str(self.path.parent))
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

    @staticmethod
    def _validate_owner(owner_id: str) -> str:
        if not isinstance(owner_id, str) or not owner_id.strip() or len(owner_id) > 120:
            raise ValueError("A valid memory owner is required.")
        return owner_id.strip()

    def save(self, owner_id: str, title: str, content: str, category: str = "note") -> dict[str, Any]:
        owner = self._validate_owner(owner_id)
        title = title.strip() if isinstance(title, str) else ""
        content = content.strip() if isinstance(content, str) else ""
        category = category.strip() if isinstance(category, str) else ""
        if not title or len(title) > MAX_TITLE_LENGTH:
            raise ValueError(f"Title must contain 1–{MAX_TITLE_LENGTH} characters.")
        if not content or len(content) > MAX_CONTENT_LENGTH:
            raise ValueError(f"Content must contain 1–{MAX_CONTENT_LENGTH} characters.")
        if not category or len(category) > MAX_CATEGORY_LENGTH:
            raise ValueError(f"Category must contain 1–{MAX_CATEGORY_LENGTH} characters.")
        with self._lock:
            rows = self._read()
            now = datetime.now(timezone.utc).isoformat()
            record = {"id": str(uuid.uuid4()), "owner_id": owner, "title": title,
                      "content": content, "category": category, "created_at": now, "updated_at": now}
            rows.append(record)
            self._write(rows)
            return record

    def list_memories(self, owner_id: str, limit: int = 100) -> list[dict[str, Any]]:
        owner = self._validate_owner(owner_id)
        if not isinstance(limit, int) or not 1 <= limit <= 200:
            raise ValueError("Limit must be between 1 and 200.")
        with self._lock:
            rows = [row for row in self._read() if row.get("owner_id") == owner]
            return list(reversed(rows[-limit:]))

    def search(self, owner_id: str, query: str, limit: int = 20) -> list[dict[str, Any]]:
        owner = self._validate_owner(owner_id)
        query = query.strip().casefold() if isinstance(query, str) else ""
        if not query or len(query) > 200:
            raise ValueError("Search query must contain 1–200 characters.")
        if not isinstance(limit, int) or not 1 <= limit <= 100:
            raise ValueError("Limit must be between 1 and 100.")
        with self._lock:
            matches = [row for row in self._read()
                       if row.get("owner_id") == owner and
                       query in (row.get("title", "") + " " + row.get("content", "") + " " +
                                 row.get("category", "")).casefold()]
            return list(reversed(matches[-limit:]))

    def delete(self, owner_id: str, memory_id: str) -> bool:
        owner = self._validate_owner(owner_id)
        with self._lock:
            rows = self._read()
            kept = [row for row in rows if not (row.get("owner_id") == owner and row.get("id") == memory_id)]
            if len(kept) == len(rows):
                return False
            self._write(kept)
            return True
