"""Owner-scoped text file storage with opaque server-generated paths.

Only bounded UTF-8 text files with approved extensions are supported.
Callers never supply filesystem paths.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


MAX_FILE_BYTES = 1_000_000
MAX_FILENAME_LENGTH = 120
ALLOWED_EXTENSIONS = {".txt", ".md", ".json", ".csv", ".log"}
_FILENAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._ -]{0,119}$")


class WorkspaceFileStore:
    """Private-root file store with owner isolation and no caller-controlled paths."""

    def __init__(self, root: str | Path):
        self.root = Path(root).expanduser().resolve()
        self.index_path = self.root / "index.json"
        self._lock = threading.RLock()

    @staticmethod
    def _owner(owner_id: str) -> str:
        if not isinstance(owner_id, str) or not owner_id.strip() or len(owner_id) > 120:
            raise ValueError("A valid file owner is required.")
        return owner_id.strip()

    @staticmethod
    def _filename(filename: str) -> str:
        if not isinstance(filename, str) or not _FILENAME_RE.fullmatch(filename):
            raise ValueError("Filename must be a simple name without path separators.")
        if filename in {".", ".."} or Path(filename).name != filename:
            raise ValueError("Path components are not allowed.")
        if Path(filename).suffix.lower() not in ALLOWED_EXTENSIONS:
            raise ValueError("Unsupported file extension.")
        return filename

    def _read_index(self) -> list[dict[str, Any]]:
        if not self.index_path.exists():
            return []
        try:
            rows = json.loads(self.index_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise RuntimeError("File index is unreadable; refusing to overwrite it.") from exc
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            raise RuntimeError("File index has an invalid format; refusing to overwrite it.")
        return rows

    def _write_index(self, rows: list[dict[str, Any]]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(prefix=".index-", suffix=".tmp", dir=str(self.root))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(rows, handle, ensure_ascii=False, indent=2)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(name, self.index_path)
        finally:
            try:
                os.unlink(name)
            except FileNotFoundError:
                pass

    def _blob_path(self, owner: str, file_id: str, extension: str) -> Path:
        if not isinstance(file_id, str) or not re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", file_id):
            raise ValueError("Invalid file ID.")
        try:
            parsed = uuid.UUID(file_id)
        except (ValueError, AttributeError) as exc:
            raise ValueError("Invalid file ID.") from exc
        if str(parsed) != file_id:
            raise ValueError("Invalid file ID.")
        owner_key = hashlib.sha256(owner.encode("utf-8")).hexdigest()
        folder = self.root / owner_key
        path = folder / (file_id + extension.lower())
        if path.parent != folder:
            raise ValueError("Invalid file location.")
        return path

    def save(self, owner_id: str, filename: str, content: str) -> dict[str, Any]:
        owner = self._owner(owner_id)
        name = self._filename(filename)
        if not isinstance(content, str):
            raise ValueError("File content must be UTF-8 text.")
        raw = content.encode("utf-8")
        if not raw or len(raw) > MAX_FILE_BYTES:
            raise ValueError(f"File content must contain 1–{MAX_FILE_BYTES} bytes.")
        file_id = str(uuid.uuid4())
        extension = Path(name).suffix.lower()
        path = self._blob_path(owner, file_id, extension)
        with self._lock:
            rows = self._read_index()
            path.parent.mkdir(parents=True, exist_ok=True)
            fd, temp_name = tempfile.mkstemp(prefix=".upload-", suffix=".tmp", dir=str(path.parent))
            try:
                with os.fdopen(fd, "wb") as handle:
                    handle.write(raw)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(temp_name, path)
            finally:
                try:
                    os.unlink(temp_name)
                except FileNotFoundError:
                    pass
            record = {"id": file_id, "owner_id": owner, "filename": name,
                      "extension": extension, "size_bytes": len(raw),
                      "created_at": datetime.now(timezone.utc).isoformat()}
            rows.append(record)
            try:
                self._write_index(rows)
            except Exception:
                path.unlink(missing_ok=True)
                raise
            return record

    def list_files(self, owner_id: str, limit: int = 100) -> list[dict[str, Any]]:
        owner = self._owner(owner_id)
        if not isinstance(limit, int) or not 1 <= limit <= 200:
            raise ValueError("Limit must be between 1 and 200.")
        with self._lock:
            rows = [row for row in self._read_index() if row.get("owner_id") == owner]
            return list(reversed(rows[-limit:]))

    def read(self, owner_id: str, file_id: str) -> dict[str, Any] | None:
        owner = self._owner(owner_id)
        with self._lock:
            row = next((item for item in self._read_index()
                        if item.get("id") == file_id and item.get("owner_id") == owner), None)
            if row is None:
                return None
            path = self._blob_path(owner, row["id"], row["extension"])
            try:
                content = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError) as exc:
                raise RuntimeError("Stored file is unavailable or unreadable.") from exc
            return {"file": row, "content": content}

    def delete(self, owner_id: str, file_id: str) -> bool:
        owner = self._owner(owner_id)
        with self._lock:
            rows = self._read_index()
            row = next((item for item in rows
                        if item.get("id") == file_id and item.get("owner_id") == owner), None)
            if row is None:
                return False
            path = self._blob_path(owner, row["id"], row["extension"])
            path.unlink(missing_ok=True)
            self._write_index([item for item in rows if item.get("id") != file_id])
            return True
