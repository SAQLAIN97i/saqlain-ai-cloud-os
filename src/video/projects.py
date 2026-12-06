"""Validated, owner-scoped video project plans.

This module stores storyboard metadata only. It does not fetch assets, invoke
models, encode media or launch render processes.
"""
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

MAX_PROJECTS_PER_OWNER = 100
MAX_SCENES = 100
MAX_SCENE_TEXT = 4000
MAX_PROJECT_TITLE = 160
MAX_PROJECT_BYTES = 500_000
ASPECT_RATIOS = {"9:16", "16:9", "1:1", "4:5"}
_SCENE_KEYS = {"narration", "visual_prompt", "duration_seconds", "asset_ids", "voice_profile", "language", "speech_speed", "delivery_style"}


class VideoProjectStore:
    def __init__(self, path: str | Path):
        self.path = Path(path).expanduser().resolve()
        self._lock = threading.RLock()

    @staticmethod
    def _owner(owner_id: str) -> str:
        if not isinstance(owner_id, str) or not owner_id.strip() or len(owner_id) > 120:
            raise ValueError("A valid project owner is required.")
        return owner_id.strip()

    @staticmethod
    def _read(path: Path) -> list[dict[str, Any]]:
        if not path.exists():
            return []
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise RuntimeError("Video project store is unreadable; refusing to overwrite it.") from exc
        if not isinstance(data, list) or any(not isinstance(row, dict) for row in data):
            raise RuntimeError("Video project store has an invalid format.")
        return data

    def _write(self, rows: list[dict[str, Any]]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(prefix=".video-projects-", suffix=".tmp", dir=str(self.path.parent))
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
    def _validate(title: str, aspect_ratio: str, scenes: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if not isinstance(title, str) or not title.strip() or len(title.strip()) > MAX_PROJECT_TITLE:
            raise ValueError("Project title must contain 1–160 characters.")
        if aspect_ratio not in ASPECT_RATIOS:
            raise ValueError("Unsupported aspect ratio.")
        if not isinstance(scenes, list) or not 1 <= len(scenes) <= MAX_SCENES:
            raise ValueError("A project must contain 1–100 scenes.")
        normalized = []
        for index, scene in enumerate(scenes, 1):
            if not isinstance(scene, dict) or set(scene) - (_SCENE_KEYS | {"scene_number"}):
                raise ValueError(f"Scene {index} has unsupported fields.")
            supplied_number = scene.get("scene_number", index)
            if not isinstance(supplied_number, int) or isinstance(supplied_number, bool) or supplied_number != index:
                raise ValueError(f"Scene {index} has an invalid derived scene number.")
            narration = scene.get("narration", "")
            prompt = scene.get("visual_prompt", "")
            duration = scene.get("duration_seconds", 5)
            assets = scene.get("asset_ids", [])
            voice_profile = scene.get("voice_profile", "")
            language = scene.get("language", "")
            speech_speed = scene.get("speech_speed", 1.0)
            delivery_style = scene.get("delivery_style", "")
            if not isinstance(narration, str) or len(narration) > MAX_SCENE_TEXT:
                raise ValueError(f"Scene {index} narration is invalid or too long.")
            if not isinstance(prompt, str) or len(prompt) > MAX_SCENE_TEXT:
                raise ValueError(f"Scene {index} visual prompt is invalid or too long.")
            if not isinstance(duration, (int, float)) or isinstance(duration, bool) or not 0.5 <= duration <= 120:
                raise ValueError(f"Scene {index} duration must be between 0.5 and 120 seconds.")
            if not isinstance(voice_profile, str) or len(voice_profile) > 100:
                raise ValueError(f"Scene {index} voice profile is invalid.")
            if not isinstance(language, str) or len(language) > 35 or (language and not re.fullmatch(r"[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8})*", language)):
                raise ValueError(f"Scene {index} language tag is invalid.")
            if not isinstance(speech_speed, (int, float)) or isinstance(speech_speed, bool) or not 0.25 <= speech_speed <= 4.0:
                raise ValueError(f"Scene {index} speech speed must be between 0.25 and 4.0.")
            if not isinstance(delivery_style, str) or len(delivery_style) > 200:
                raise ValueError(f"Scene {index} delivery style is invalid.")
            if not isinstance(assets, list) or len(assets) > 20 or any(
                not isinstance(item, str) or not re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", item)
                for item in assets
            ):
                raise ValueError(f"Scene {index} asset references must be opaque UUIDs.")
            normalized.append({
                "scene_number": index,
                "narration": narration,
                "visual_prompt": prompt,
                "duration_seconds": float(duration),
                "asset_ids": assets,
                "voice_profile": voice_profile.strip(),
                "language": language.strip(),
                "speech_speed": float(speech_speed),
                "delivery_style": delivery_style.strip(),
            })
        return normalized

    def create(self, owner_id: str, title: str, aspect_ratio: str,
               scenes: list[dict[str, Any]]) -> dict[str, Any]:
        owner = self._owner(owner_id)
        normalized = self._validate(title, aspect_ratio, scenes)
        record = {
            "id": str(uuid.uuid4()),
            "owner_id": owner,
            "title": title.strip(),
            "aspect_ratio": aspect_ratio,
            "status": "planned",
            "scenes": normalized,
            "total_duration_seconds": round(sum(row["duration_seconds"] for row in normalized), 2),
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        if len(json.dumps(record, ensure_ascii=False).encode("utf-8")) > MAX_PROJECT_BYTES:
            raise ValueError("Video project exceeds the storage size limit.")
        with self._lock:
            rows = self._read(self.path)
            if sum(row.get("owner_id") == owner for row in rows) >= MAX_PROJECTS_PER_OWNER:
                raise ValueError("Project limit reached for this owner.")
            rows.append(record)
            self._write(rows)
        return record

    def list_projects(self, owner_id: str, limit: int = 50) -> list[dict[str, Any]]:
        owner = self._owner(owner_id)
        if not isinstance(limit, int) or not 1 <= limit <= 100:
            raise ValueError("Limit must be between 1 and 100.")
        with self._lock:
            rows = [row for row in self._read(self.path) if row.get("owner_id") == owner]
            return list(reversed(rows[-limit:]))

    def get(self, owner_id: str, project_id: str) -> dict[str, Any] | None:
        owner = self._owner(owner_id)
        with self._lock:
            return next((row for row in self._read(self.path)
                         if row.get("owner_id") == owner and row.get("id") == project_id), None)

    def update(self, owner_id: str, project_id: str, title: str,
               aspect_ratio: str, scenes: list[dict[str, Any]]) -> dict[str, Any] | None:
        """Replace a storyboard owned by the actor after validating every scene."""
        owner = self._owner(owner_id)
        if not isinstance(project_id, str) or not re.fullmatch(
            r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", project_id
        ):
            return None
        normalized = self._validate(title, aspect_ratio, scenes)
        with self._lock:
            rows = self._read(self.path)
            for index, row in enumerate(rows):
                if row.get("owner_id") == owner and row.get("id") == project_id:
                    updated = {
                        **row,
                        "title": title.strip(),
                        "aspect_ratio": aspect_ratio,
                        "scenes": normalized,
                        "total_duration_seconds": round(sum(scene["duration_seconds"] for scene in normalized), 2),
                        "updated_at": datetime.now(timezone.utc).isoformat(),
                    }
                    if len(json.dumps(updated, ensure_ascii=False).encode("utf-8")) > MAX_PROJECT_BYTES:
                        raise ValueError("Video project exceeds the storage size limit.")
                    rows[index] = updated
                    self._write(rows)
                    return updated
        return None


    def attach_scene_asset(
        self,
        owner_id: str,
        project_id: str,
        scene_number: int,
        asset_id: str,
        *,
        replace_existing: bool = True,
    ) -> dict[str, Any] | None:
        """Atomically attach an owner-owned opaque media ID to a storyboard scene."""
        owner = self._owner(owner_id)
        if not isinstance(project_id, str) or not re.fullmatch(
            r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", project_id
        ):
            return None
        if not isinstance(scene_number, int) or isinstance(scene_number, bool) or scene_number < 1:
            raise ValueError("scene_number must be a positive one-based integer.")
        if not isinstance(asset_id, str) or not re.fullmatch(
            r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", asset_id
        ):
            raise ValueError("asset_id must be an opaque media UUID.")
        if not isinstance(replace_existing, bool):
            raise ValueError("replace_existing must be boolean.")
        with self._lock:
            rows = self._read(self.path)
            for index, row in enumerate(rows):
                if row.get("owner_id") != owner or row.get("id") != project_id:
                    continue
                # Stored normalized scenes include a derived scene_number field;
                # strip it before passing the records back through _validate.
                scenes = [
                    {key: value for key, value in scene.items() if key != "scene_number"}
                    for scene in row.get("scenes", [])
                ]
                if scene_number > len(scenes):
                    raise IndexError("Storyboard scene number is out of range.")
                current = list(scenes[scene_number - 1].get("asset_ids", []))
                if replace_existing:
                    # Keep the newly generated image first for the renderer while
                    # retaining up to 19 previous alternates for manual selection.
                    updated_assets = ([asset_id] + [item for item in current if item != asset_id])[:20]
                else:
                    updated_assets = current if asset_id in current else current + [asset_id]
                if len(updated_assets) > 20:
                    raise ValueError("A scene cannot reference more than 20 media assets.")
                scenes[scene_number - 1]["asset_ids"] = updated_assets
                normalized = self._validate(row["title"], row["aspect_ratio"], scenes)
                updated = {
                    **row,
                    "scenes": normalized,
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                }
                if len(json.dumps(updated, ensure_ascii=False).encode("utf-8")) > MAX_PROJECT_BYTES:
                    raise ValueError("Video project exceeds the storage size limit.")
                rows[index] = updated
                self._write(rows)
                return updated
        return None
