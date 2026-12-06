"""Queue integration for owner-scoped storyboard rendering."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from src.jobs.sqlite_queue import SQLiteJobQueue
from src.video.assets import MediaAssetStore
from src.video.outputs import RenderOutputStore
from src.video.projects import VideoProjectStore
from src.video.rendering import build_render_payload, execute_render, validate_render_budget


RENDER_AGENT_ID = "video-renderer"


def enqueue_video_render(
    queue: SQLiteJobQueue,
    projects: VideoProjectStore,
    owner_id: str,
    project_id: str,
    budget: dict[str, Any] | None = None,
) -> dict[str, Any]:
    payload = build_render_payload(projects, owner_id, project_id, budget)
    # The owner is copied from trusted server context, never accepted from payload input.
    payload["owner_id"] = owner_id
    return queue.enqueue(
        task_id=f"render:{project_id}", agent_id=RENDER_AGENT_ID,
        payload=payload, owner_id=owner_id, max_attempts=2,
    )


class QueuedVideoRenderAdapter:
    """Trusted adapter; the actual renderer must be injected by the host."""
    def __init__(self, projects: VideoProjectStore, assets: MediaAssetStore,
                 outputs: RenderOutputStore, renderer):
        self.projects = projects
        self.assets = assets
        self.outputs = outputs
        self.renderer = renderer

    def execute(self, payload: dict[str, Any], heartbeat: Callable[[], bool]) -> dict[str, Any]:
        if not isinstance(payload, dict) or set(payload) != {
            "project_id", "render_budget", "owner_id", "__job_owner_id"
        }:
            raise ValueError("Invalid render job payload.")
        owner_id = payload["__job_owner_id"]
        if not isinstance(owner_id, str) or payload["owner_id"] != owner_id:
            raise ValueError("Render job owner does not match the queue owner.")
        project_id = payload["project_id"]
        budget = validate_render_budget(payload["render_budget"])
        project = self.projects.get(owner_id, project_id)
        if project is None:
            raise LookupError("Video project not found for this owner.")

        def read_asset(asset_id: str) -> bytes:
            result = self.assets.read_bytes(owner_id, asset_id)
            if result is None:
                raise LookupError("Referenced media asset not found for this owner.")
            return result[1]

        result = execute_render(
            self.renderer, project, read_asset, budget, heartbeat
        )
        mime_type = result.get("mime_type")
        filename = result.get("filename", f"{project_id}.mp4")
        output_path = result.get("output_path")
        if output_path is not None:
            path = Path(output_path)
            try:
                if not path.is_file() or path.stat().st_size != result.get("output_bytes"):
                    raise ValueError("Renderer output file size does not match its metadata.")
                record = self.outputs.save_file(owner_id, project_id, filename, mime_type, path)
            finally:
                path.unlink(missing_ok=True)
        else:
            raw = result.get("output_bytes_data")
            if not isinstance(raw, bytes):
                raise ValueError("Renderer must return output_path or output_bytes_data.")
            if result.get("output_bytes") != len(raw):
                raise ValueError("Renderer output byte count does not match its data.")
            record = self.outputs.save(owner_id, project_id, filename, mime_type, raw)
        return {"output": record}
