"""Private owner-scoped media storage for base64 and raw streaming uploads.

The legacy base64 method is bounded; raw streaming has no default byte cap.
Stored bytes remain private and are never served directly by this module.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import os
import re
import tempfile
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

MAX_ASSET_BYTES = 5_000_000
MAX_ASSETS_PER_OWNER = 500
MAX_FILENAME_LENGTH = 120
MEDIA_TYPES = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/gif": ".gif",
    "audio/mpeg": ".mp3",
    "audio/wav": ".wav",
    "audio/ogg": ".ogg",
    "audio/mp4": ".m4a",
    "video/mp4": ".mp4",
    "video/webm": ".webm",
}
_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._ -]{0,119}$")


class MediaAssetStore:
    def __init__(self, root: str | Path):
        self.root = Path(root).expanduser().resolve()
        self.index_path = self.root / "index.json"
        self._lock = threading.RLock()

    @contextmanager
    def _locked(self):
        """Serialize index operations across threads and cooperating POSIX processes."""
        with self._lock:
            self.root.mkdir(parents=True, exist_ok=True)
            lock_fd = os.open(self.root / ".index.lock", os.O_CREAT | os.O_RDWR, 0o600)
            fcntl_module = None
            lock_acquired = False
            try:
                try:
                    import fcntl as fcntl_module
                    fcntl_module.flock(lock_fd, fcntl_module.LOCK_EX)
                    lock_acquired = True
                except ImportError:
                    # Thread safety remains available on platforms without POSIX flock.
                    fcntl_module = None
                yield
            finally:
                if fcntl_module is not None and lock_acquired:
                    fcntl_module.flock(lock_fd, fcntl_module.LOCK_UN)
                os.close(lock_fd)

    @staticmethod
    def _owner(owner_id: str) -> str:
        if not isinstance(owner_id, str) or not owner_id.strip() or len(owner_id) > 120:
            raise ValueError("A valid media asset owner is required.")
        return owner_id.strip()

    @staticmethod
    def _name(filename: str) -> str:
        if not isinstance(filename, str) or not _NAME_RE.fullmatch(filename):
            raise ValueError("Filename must be a simple name without path separators.")
        return filename

    @staticmethod
    def _validate_signature(mime_type: str, raw: bytes) -> None:
        signatures = {
            "image/jpeg": raw.startswith(b"\xff\xd8\xff"),
            "image/png": raw.startswith(b"\x89PNG\r\n\x1a\n"),
            "image/webp": len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP",
            "image/gif": raw.startswith((b"GIF87a", b"GIF89a")),
            "audio/mpeg": raw.startswith(b"ID3") or (len(raw) > 1 and raw[0] == 0xff and raw[1] & 0xe0 == 0xe0),
            "audio/wav": len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WAVE",
            "audio/ogg": raw.startswith(b"OggS"),
            "audio/mp4": len(raw) >= 12 and raw[4:8] == b"ftyp",
            "video/mp4": len(raw) >= 12 and raw[4:8] == b"ftyp",
            "video/webm": raw.startswith(b"\x1aE\xdf\xa3"),
        }
        if not signatures.get(mime_type, False):
            raise ValueError("Media bytes do not match the declared supported media type.")

    def _read_index(self) -> list[dict[str, Any]]:
        if not self.index_path.exists():
            return []
        try:
            rows = json.loads(self.index_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise RuntimeError("Media index is unreadable; refusing to overwrite it.") from exc
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            raise RuntimeError("Media index has an invalid format.")
        return rows

    def _write_index(self, rows: list[dict[str, Any]]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(prefix=".media-index-", suffix=".tmp", dir=str(self.root))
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

    def _asset_path(self, owner: str, asset_id: str, extension: str) -> Path:
        if not isinstance(asset_id, str) or not re.fullmatch(
            r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", asset_id
        ):
            raise ValueError("Invalid asset ID.")
        owner_key = hashlib.sha256(owner.encode("utf-8")).hexdigest()
        folder = self.root / owner_key
        path = folder / (asset_id + extension)
        if path.parent != folder:
            raise ValueError("Invalid asset location.")
        return path

    def save_base64(self, owner_id: str, filename: str, mime_type: str,
                    content_base64: str) -> dict[str, Any]:
        owner = self._owner(owner_id)
        name = self._name(filename)
        if mime_type not in MEDIA_TYPES:
            raise ValueError("Unsupported media type.")
        if not isinstance(content_base64, str) or len(content_base64) > ((MAX_ASSET_BYTES + 2) // 3) * 4 + 8:
            raise ValueError("Base64 payload is invalid or too large.")
        try:
            raw = base64.b64decode(content_base64, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ValueError("Invalid base64 media payload.") from exc
        if not raw or len(raw) > MAX_ASSET_BYTES:
            raise ValueError(f"Media must contain 1–{MAX_ASSET_BYTES} bytes.")
        self._validate_signature(mime_type, raw)
        extension = MEDIA_TYPES[mime_type]
        asset_id = str(uuid.uuid4())
        path = self._asset_path(owner, asset_id, extension)
        record = {
            "id": asset_id, "owner_id": owner, "filename": name,
            "mime_type": mime_type, "size_bytes": len(raw),
            "sha256": hashlib.sha256(raw).hexdigest(),
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        with self._locked():
            rows = self._read_index()
            if sum(row.get("owner_id") == owner for row in rows) >= MAX_ASSETS_PER_OWNER:
                raise ValueError("Media asset limit reached for this owner.")
            path.parent.mkdir(parents=True, exist_ok=True)
            fd, temp_name = tempfile.mkstemp(prefix=".asset-", suffix=".tmp", dir=str(path.parent))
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
            rows.append(record)
            try:
                self._write_index(rows)
            except Exception:
                path.unlink(missing_ok=True)
                raise
        return record

    def save_stream(
        self,
        owner_id: str,
        filename: str,
        mime_type: str,
        source,
        *,
        content_length: int | None = None,
        max_bytes: int | None = None,
        chunk_size: int = 1024 * 1024,
    ) -> dict[str, Any]:
        """Persist a streamed upload without buffering the complete media file.

        There is no default application-level byte ceiling. A deployment may
        supply max_bytes; reverse proxies, storage quotas and worker resources
        should also be configured at the infrastructure layer.
        """
        owner = self._owner(owner_id)
        name = self._name(filename)
        if mime_type not in MEDIA_TYPES:
            raise ValueError("Unsupported media type.")
        if content_length is not None and (
            not isinstance(content_length, int) or isinstance(content_length, bool) or content_length <= 0
        ):
            raise ValueError("Content length must be a positive integer.")
        if max_bytes is not None and (
            not isinstance(max_bytes, int) or isinstance(max_bytes, bool) or max_bytes <= 0
        ):
            raise ValueError("Maximum upload bytes must be a positive integer or None.")
        if max_bytes is not None and content_length is not None and content_length > max_bytes:
            raise ValueError("Media upload exceeds the configured deployment limit.")
        if not isinstance(chunk_size, int) or isinstance(chunk_size, bool) or not 4096 <= chunk_size <= 8 * 1024 * 1024:
            raise ValueError("Stream chunk size must be between 4 KiB and 8 MiB.")
        if not callable(getattr(source, "read", None)):
            raise ValueError("A readable binary stream is required.")

        asset_id = str(uuid.uuid4())
        path = self._asset_path(owner, asset_id, MEDIA_TYPES[mime_type])
        digest = hashlib.sha256()
        size = 0
        signature = bytearray()
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, temp_name = tempfile.mkstemp(prefix=".asset-stream-", suffix=".tmp", dir=str(path.parent))
        try:
            with os.fdopen(fd, "wb") as handle:
                remaining = content_length
                while remaining is None or remaining > 0:
                    request_size = chunk_size if remaining is None else min(chunk_size, remaining)
                    chunk = source.read(request_size)
                    if not chunk:
                        if remaining not in (None, 0):
                            raise ValueError("Media upload ended before the declared content length.")
                        break
                    if not isinstance(chunk, bytes):
                        raise ValueError("Media upload stream must return bytes.")
                    if remaining is not None and len(chunk) > remaining:
                        raise ValueError("Media upload stream exceeded the declared content length.")
                    if max_bytes is not None and size + len(chunk) > max_bytes:
                        raise ValueError("Media upload exceeds the configured deployment limit.")
                    if len(signature) < 16:
                        signature.extend(chunk[:16 - len(signature)])
                    handle.write(chunk)
                    digest.update(chunk)
                    size += len(chunk)
                    if remaining is not None:
                        remaining -= len(chunk)
                if size == 0:
                    raise ValueError("Media upload must not be empty.")
                self._validate_signature(mime_type, bytes(signature))
                handle.flush()
                os.fsync(handle.fileno())

            record = {
                "id": asset_id, "owner_id": owner, "filename": name,
                "mime_type": mime_type, "size_bytes": size,
                "sha256": digest.hexdigest(),
                "created_at": datetime.now(timezone.utc).isoformat(),
            }
            with self._locked():
                rows = self._read_index()
                if sum(row.get("owner_id") == owner for row in rows) >= MAX_ASSETS_PER_OWNER:
                    raise ValueError("Media asset limit reached for this owner.")
                os.replace(temp_name, path)
                rows.append(record)
                try:
                    self._write_index(rows)
                except Exception:
                    path.unlink(missing_ok=True)
                    raise
            return record
        finally:
            try:
                os.unlink(temp_name)
            except FileNotFoundError:
                pass

    def get_metadata(self, owner_id: str, asset_id: str) -> dict[str, Any] | None:
        """Return metadata only when an opaque asset ID belongs to the owner."""
        owner = self._owner(owner_id)
        if not isinstance(asset_id, str) or not re.fullmatch(
            r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", asset_id
        ):
            return None
        with self._locked():
            row = next((item for item in self._read_index()
                        if item.get("id") == asset_id and item.get("owner_id") == owner), None)
            return dict(row) if row is not None else None

    def list_assets(self, owner_id: str, limit: int = 100) -> list[dict[str, Any]]:
        owner = self._owner(owner_id)
        if not isinstance(limit, int) or not 1 <= limit <= 200:
            raise ValueError("Limit must be between 1 and 200.")
        with self._locked():
            rows = [row for row in self._read_index() if row.get("owner_id") == owner]
            return list(reversed(rows[-limit:]))

    def materialize_to_directory(
        self, owner_id: str, asset_id: str, directory: str | Path,
    ) -> tuple[dict[str, Any], Path] | None:
        """Copy an owned asset to a trusted temporary directory with bounded RAM.

        The destination filename is generated from the opaque asset ID and its
        stored MIME type; callers cannot supply a path or filename. The source
        handle is opened under the index lock, then copied after releasing it
        so long video reads do not block unrelated asset operations.
        """
        owner = self._owner(owner_id)
        if not isinstance(asset_id, str) or not re.fullmatch(
            r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", asset_id
        ):
            return None
        target_dir = Path(directory).expanduser().resolve()
        if not target_dir.is_dir():
            raise ValueError("A pre-existing private temporary directory is required.")
        with self._locked():
            row = next((item for item in self._read_index()
                        if item.get("id") == asset_id and item.get("owner_id") == owner), None)
            if row is None:
                return None
            try:
                extension = MEDIA_TYPES[row["mime_type"]]
                source = self._asset_path(owner, row["id"], extension)
                incoming = source.open("rb")
            except (OSError, KeyError, TypeError, ValueError) as exc:
                raise RuntimeError("Stored media asset is unavailable.") from exc
            record = dict(row)

        target = target_dir / (asset_id + extension)
        created = False
        digest = hashlib.sha256()
        size = 0
        try:
            with incoming:
                with target.open("xb") as outgoing:
                    created = True
                    while True:
                        chunk = incoming.read(1024 * 1024)
                        if not chunk:
                            break
                        outgoing.write(chunk)
                        digest.update(chunk)
                        size += len(chunk)
                    outgoing.flush()
                    os.fsync(outgoing.fileno())
            if size != record.get("size_bytes") or digest.hexdigest() != record.get("sha256"):
                target.unlink(missing_ok=True)
                raise RuntimeError("Stored media asset integrity check failed.")
            return record, target
        except (OSError, KeyError, TypeError, ValueError) as exc:
            if created:
                target.unlink(missing_ok=True)
            raise RuntimeError("Stored media asset is unavailable.") from exc

    def read_bytes(self, owner_id: str, asset_id: str) -> tuple[dict[str, Any], bytes] | None:
        owner = self._owner(owner_id)
        with self._locked():
            row = next((item for item in self._read_index()
                        if item.get("id") == asset_id and item.get("owner_id") == owner), None)
            if row is None:
                return None
            path = self._asset_path(owner, row["id"], MEDIA_TYPES[row["mime_type"]])
            try:
                raw = path.read_bytes()
            except OSError as exc:
                raise RuntimeError("Stored media asset is unavailable.") from exc
            if len(raw) != row["size_bytes"] or hashlib.sha256(raw).hexdigest() != row["sha256"]:
                raise RuntimeError("Stored media asset integrity check failed.")
            return row, raw

    def delete(self, owner_id: str, asset_id: str) -> bool:
        owner = self._owner(owner_id)
        with self._locked():
            rows = self._read_index()
            row = next((item for item in rows
                        if item.get("id") == asset_id and item.get("owner_id") == owner), None)
            if row is None:
                return False
            path = self._asset_path(owner, row["id"], MEDIA_TYPES[row["mime_type"]])
            path.unlink(missing_ok=True)
            self._write_index([item for item in rows if item.get("id") != asset_id])
            return True
