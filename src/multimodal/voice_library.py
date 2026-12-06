"""Owner-scoped voice profile metadata backed by private audio asset IDs."""
from __future__ import annotations

import json
import os
import re
import tempfile
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from src.video.assets import MediaAssetStore

MAX_PROFILES_PER_OWNER = 100
MAX_PROFILE_NAME = 80
MAX_REFERENCE_TRANSCRIPT = 8000
MAX_INSTRUCTIONS = 1000
_PROFILE_ID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
_LANGUAGE_RE = re.compile(r"^[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8})*$")


class VoiceLibraryStore:
    """Atomic JSON voice-profile store; audio bytes remain in MediaAssetStore."""

    def __init__(self, path: str | Path, assets: MediaAssetStore):
        self.path = Path(path).expanduser().resolve()
        self.assets = assets
        self._lock = threading.RLock()

    @staticmethod
    def _owner(owner_id: str) -> str:
        if not isinstance(owner_id, str) or not owner_id.strip() or len(owner_id) > 120:
            raise ValueError("A valid voice profile owner is required.")
        return owner_id.strip()

    @staticmethod
    def _read(path: Path) -> list[dict[str, Any]]:
        if not path.exists():
            return []
        try:
            rows = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise RuntimeError("Voice library is unreadable; refusing to overwrite it.") from exc
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            raise RuntimeError("Voice library has an invalid format.")
        return rows

    def _write(self, rows: list[dict[str, Any]]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(prefix=".voice-library-", suffix=".tmp", dir=str(self.path.parent))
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

    def create(
        self,
        owner_id: str,
        name: str,
        reference_asset_id: str,
        reference_transcript: str,
        *,
        language: str | None = None,
        instructions: str | None = None,
        voice: str = "default",
    ) -> dict[str, Any]:
        owner = self._owner(owner_id)
        if not isinstance(name, str) or not name.strip() or len(name.strip()) > MAX_PROFILE_NAME:
            raise ValueError(f"Voice profile name must contain 1–{MAX_PROFILE_NAME} characters.")
        name = name.strip()
        if any(ord(char) < 32 for char in name) or "/" in name or "\\" in name:
            raise ValueError("Voice profile name contains unsupported characters.")
        if not isinstance(reference_transcript, str) or not reference_transcript.strip() or len(reference_transcript) > MAX_REFERENCE_TRANSCRIPT:
            raise ValueError(f"Reference transcript must contain 1–{MAX_REFERENCE_TRANSCRIPT} characters.")
        if language is not None and (
            not isinstance(language, str) or len(language) > 35
            or (language and not _LANGUAGE_RE.fullmatch(language))
        ):
            raise ValueError("Voice profile language must be a valid BCP-47 language tag.")
        if instructions is not None and (not isinstance(instructions, str) or len(instructions) > MAX_INSTRUCTIONS):
            raise ValueError(f"Voice instructions must be at most {MAX_INSTRUCTIONS} characters.")
        if not isinstance(voice, str) or not voice.strip() or len(voice) > 100:
            raise ValueError("Voice preset identifier is invalid.")
        asset = self.assets.read_bytes(owner, reference_asset_id)
        if asset is None:
            raise LookupError("Voice reference asset not found or not owned by this actor.")
        metadata, _raw = asset
        if not metadata["mime_type"].startswith("audio/"):
            raise ValueError("Voice reference asset must be an audio file.")

        with self._lock:
            rows = self._read(self.path)
            owned = [row for row in rows if row.get("owner_id") == owner]
            if len(owned) >= MAX_PROFILES_PER_OWNER:
                raise ValueError("Voice profile limit reached for this owner.")
            if any(row.get("name", "").casefold() == name.casefold() for row in owned):
                raise ValueError("A voice profile with this name already exists.")
            now = datetime.now(timezone.utc).isoformat()
            record = {
                "id": str(uuid.uuid4()),
                "owner_id": owner,
                "name": name,
                "reference_asset_id": reference_asset_id,
                "reference_transcript": reference_transcript.strip(),
                "language": language.strip() if language else "",
                "instructions": instructions.strip() if instructions else "",
                "voice": voice.strip(),
                "created_at": now,
                "updated_at": now,
            }
            rows.append(record)
            self._write(rows)
            return record

    def list_profiles(self, owner_id: str, limit: int = 100) -> list[dict[str, Any]]:
        owner = self._owner(owner_id)
        if not isinstance(limit, int) or not 1 <= limit <= 200:
            raise ValueError("Limit must be between 1 and 200.")
        with self._lock:
            rows = [row for row in self._read(self.path) if row.get("owner_id") == owner]
            return list(reversed(rows[-limit:]))

    def get(self, owner_id: str, profile_id: str) -> dict[str, Any] | None:
        owner = self._owner(owner_id)
        if not isinstance(profile_id, str) or not _PROFILE_ID_RE.fullmatch(profile_id):
            return None
        with self._lock:
            return next((row for row in self._read(self.path)
                         if row.get("owner_id") == owner and row.get("id") == profile_id), None)

    def delete(self, owner_id: str, profile_id: str) -> bool:
        owner = self._owner(owner_id)
        if not isinstance(profile_id, str) or not _PROFILE_ID_RE.fullmatch(profile_id):
            return False
        with self._lock:
            rows = self._read(self.path)
            kept = [row for row in rows if not (row.get("owner_id") == owner and row.get("id") == profile_id)]
            if len(kept) == len(rows):
                return False
            self._write(kept)
            return True
