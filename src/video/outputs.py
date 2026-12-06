"""Private owner-scoped storage for completed render outputs."""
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

OUTPUT_TYPES = {"video/mp4": (".mp4", b"ftyp"), "video/webm": (".webm", b"\x1aE\xdf\xa3")}


class RenderOutputStore:
    def __init__(self, root: str | Path):
        self.root = Path(root).expanduser().resolve()
        self.index_path = self.root / "index.json"
        self._lock = threading.RLock()

    @staticmethod
    def _owner(owner_id: str) -> str:
        if not isinstance(owner_id, str) or not owner_id.strip() or len(owner_id) > 120:
            raise ValueError("A valid output owner is required.")
        return owner_id.strip()

    def _rows(self) -> list[dict[str, Any]]:
        if not self.index_path.exists():
            return []
        try:
            rows = json.loads(self.index_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise RuntimeError("Render output index is unreadable; refusing to overwrite it.") from exc
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            raise RuntimeError("Render output index has an invalid format.")
        return rows

    def _write_rows(self, rows: list[dict[str, Any]]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(prefix=".render-index-", suffix=".tmp", dir=str(self.root))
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

    def _path(self, owner: str, output_id: str, extension: str) -> Path:
        if not isinstance(output_id, str) or not re.fullmatch(
            r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", output_id
        ):
            raise ValueError("Invalid render output ID.")
        folder = self.root / hashlib.sha256(owner.encode("utf-8")).hexdigest()
        return folder / (output_id + extension)

    def save(self, owner_id: str, project_id: str, filename: str,
             mime_type: str, content: bytes) -> dict[str, Any]:
        owner = self._owner(owner_id)
        if mime_type not in OUTPUT_TYPES:
            raise ValueError("Unsupported render output type.")
        if not isinstance(content, bytes) or not content:
            raise ValueError("Render output must contain non-empty bytes.")
        extension, marker = OUTPUT_TYPES[mime_type]
        if mime_type == "video/mp4":
            valid = len(content) >= 12 and content[4:8] == marker
        else:
            valid = content.startswith(marker)
        if not valid:
            raise ValueError("Rendered bytes do not match the declared media type.")
        if not isinstance(project_id, str) or not project_id.strip() or len(project_id) > 128:
            raise ValueError("A valid project ID is required.")
        if not isinstance(filename, str) or not filename.strip() or len(filename) > 120 or "/" in filename or "\\" in filename:
            raise ValueError("Invalid output filename.")
        output_id = str(uuid.uuid4())
        path = self._path(owner, output_id, extension)
        record = {
            "id": output_id, "owner_id": owner, "project_id": project_id,
            "filename": filename, "mime_type": mime_type,
            "size_bytes": len(content), "sha256": hashlib.sha256(content).hexdigest(),
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        with self._lock:
            rows = self._rows()
            path.parent.mkdir(parents=True, exist_ok=True)
            fd, temp_name = tempfile.mkstemp(prefix=".render-output-", suffix=".tmp", dir=str(path.parent))
            try:
                with os.fdopen(fd, "wb") as handle:
                    handle.write(content)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(temp_name, path)
            finally:
                try:
                    os.unlink(temp_name)
                except FileNotFoundError:
                    pass
            rows.append(record)
            try:
                self._write_rows(rows)
            except Exception:
                path.unlink(missing_ok=True)
                raise
        return record


    def save_file(self, owner_id: str, project_id: str, filename: str,
                  mime_type: str, source_path: str | Path) -> dict[str, Any]:
        """Persist a renderer file using bounded memory and verify its media signature."""
        owner = self._owner(owner_id)
        if mime_type not in OUTPUT_TYPES:
            raise ValueError("Unsupported render output type.")
        if not isinstance(project_id, str) or not project_id.strip() or len(project_id) > 128:
            raise ValueError("A valid project ID is required.")
        if not isinstance(filename, str) or not filename.strip() or len(filename) > 120 or "/" in filename or "\\" in filename:
            raise ValueError("Invalid output filename.")
        source = Path(source_path).expanduser().resolve()
        if not source.is_file():
            raise ValueError("Renderer output file is unavailable.")
        output_id = str(uuid.uuid4())
        extension, marker = OUTPUT_TYPES[mime_type]
        path = self._path(owner, output_id, extension)
        digest = hashlib.sha256()
        size = 0
        with self._lock:
            rows = self._rows()
            path.parent.mkdir(parents=True, exist_ok=True)
            fd, temp_name = tempfile.mkstemp(prefix=".render-output-", suffix=".tmp", dir=str(path.parent))
            try:
                with source.open("rb") as incoming, os.fdopen(fd, "wb") as outgoing:
                    signature = incoming.read(16)
                    if mime_type == "video/mp4":
                        if len(signature) < 12 or signature[4:8] != marker:
                            raise ValueError("Rendered file does not match the declared media type.")
                    elif not signature.startswith(marker):
                        raise ValueError("Rendered file does not match the declared media type.")
                    outgoing.write(signature)
                    digest.update(signature)
                    size += len(signature)
                    while True:
                        chunk = incoming.read(1024 * 1024)
                        if not chunk:
                            break
                        outgoing.write(chunk)
                        digest.update(chunk)
                        size += len(chunk)
                    if size <= 0:
                        raise ValueError("Render output must be non-empty.")
                    outgoing.flush()
                    os.fsync(outgoing.fileno())
                os.replace(temp_name, path)
            finally:
                try:
                    os.unlink(temp_name)
                except FileNotFoundError:
                    pass
            record = {
                "id": output_id, "owner_id": owner, "project_id": project_id,
                "filename": filename, "mime_type": mime_type,
                "size_bytes": size, "sha256": digest.hexdigest(),
                "created_at": datetime.now(timezone.utc).isoformat(),
            }
            rows.append(record)
            try:
                self._write_rows(rows)
            except Exception:
                path.unlink(missing_ok=True)
                raise
        return record

    def list_outputs(self, owner_id: str, limit: int = 50) -> list[dict[str, Any]]:
        owner = self._owner(owner_id)
        if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 100:
            raise ValueError("Limit must be between 1 and 100.")
        with self._lock:
            rows = [row for row in self._rows() if row.get("owner_id") == owner]
            return list(reversed(rows[-limit:]))


    def open_download(self, owner_id: str, output_id: str):
        """Return verified metadata and a rewound file handle for bounded streaming.

        Integrity is checked in fixed-size chunks before response headers are sent;
        the returned handle is then rewound for the actual download.
        """
        owner = self._owner(owner_id)
        with self._lock:
            row = next((item for item in self._rows()
                        if item.get("id") == output_id and item.get("owner_id") == owner), None)
            if row is None:
                return None
            try:
                extension = OUTPUT_TYPES[row["mime_type"]][0]
                path = self._path(owner, row["id"], extension)
                handle = path.open("rb")
            except (OSError, KeyError, ValueError, TypeError) as exc:
                raise RuntimeError("Stored render output is unavailable.") from exc
            try:
                if os.fstat(handle.fileno()).st_size != row.get("size_bytes"):
                    raise RuntimeError("Stored render output integrity check failed.")
                digest = hashlib.sha256()
                while True:
                    chunk = handle.read(256 * 1024)
                    if not chunk:
                        break
                    digest.update(chunk)
                if digest.hexdigest() != row.get("sha256"):
                    raise RuntimeError("Stored render output integrity check failed.")
                handle.seek(0)
                return dict(row), handle
            except Exception:
                handle.close()
                raise

    def read(self, owner_id: str, output_id: str) -> tuple[dict[str, Any], bytes] | None:
        owner = self._owner(owner_id)
        with self._lock:
            row = next((item for item in self._rows()
                        if item.get("id") == output_id and item.get("owner_id") == owner), None)
            if row is None:
                return None
            extension = OUTPUT_TYPES[row["mime_type"]][0]
            try:
                raw = self._path(owner, row["id"], extension).read_bytes()
            except OSError as exc:
                raise RuntimeError("Stored render output is unavailable.") from exc
            if len(raw) != row["size_bytes"] or hashlib.sha256(raw).hexdigest() != row["sha256"]:
                raise RuntimeError("Stored render output integrity check failed.")
            return row, raw
