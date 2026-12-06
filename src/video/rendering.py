"""Safe render orchestration contracts; no shell or renderer is launched here.

A production host must inject a trusted renderer implementation. Queue payloads
contain only opaque project identifiers and bounded render settings, never
commands, filesystem paths, or caller-supplied executable arguments.
"""
from __future__ import annotations

from typing import Any, Callable, Protocol
import time

from src.video.projects import VideoProjectStore

MAX_RENDER_SECONDS = 900
MAX_OUTPUT_BYTES = 250_000_000
DEFAULT_WALL_SECONDS = 300
MAX_WALL_SECONDS = 1800
MAX_WIDTH = 1920
MAX_HEIGHT = 1920
MAX_FPS = 30
ALLOWED_PRESETS = {"draft", "standard"}


def validate_render_budget(budget: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(budget, dict) or set(budget) - {
        "preset", "width", "height", "fps", "max_duration_seconds",
        "max_output_bytes", "max_wall_seconds",
    }:
        raise ValueError("Render budget contains unsupported fields.")
    preset = budget.get("preset", "draft")
    width = budget.get("width", 720)
    height = budget.get("height", 1280)
    fps = budget.get("fps", 24)
    duration = budget.get("max_duration_seconds", MAX_RENDER_SECONDS)
    output_bytes = budget.get("max_output_bytes", 100_000_000)
    wall_seconds = budget.get("max_wall_seconds", DEFAULT_WALL_SECONDS)
    if preset not in ALLOWED_PRESETS:
        raise ValueError("Unsupported render preset.")
    for name, value, maximum in (
        ("width", width, MAX_WIDTH), ("height", height, MAX_HEIGHT),
        ("fps", fps, MAX_FPS), ("max_duration_seconds", duration, MAX_RENDER_SECONDS),
        ("max_output_bytes", output_bytes, MAX_OUTPUT_BYTES),
        ("max_wall_seconds", wall_seconds, MAX_WALL_SECONDS),
    ):
        if not isinstance(value, int) or isinstance(value, bool) or value < 1 or value > maximum:
            raise ValueError(f"{name} must be an integer between 1 and {maximum}.")
    if width % 2 or height % 2:
        raise ValueError("Render width and height must be even numbers.")
    return {
        "preset": preset, "width": width, "height": height, "fps": fps,
        "max_duration_seconds": duration, "max_output_bytes": output_bytes,
        "max_wall_seconds": wall_seconds,
    }


def build_render_payload(
    projects: VideoProjectStore,
    owner_id: str,
    project_id: str,
    budget: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Validate ownership and return a minimal, queue-safe render payload."""
    project = projects.get(owner_id, project_id)
    if project is None:
        raise LookupError("Video project not found.")
    normalized_budget = validate_render_budget(budget or {})
    if project["total_duration_seconds"] > normalized_budget["max_duration_seconds"]:
        raise ValueError("Project duration exceeds the render budget.")
    return {"project_id": project_id, "render_budget": normalized_budget}


class Renderer(Protocol):
    def render(
        self,
        project: dict[str, Any],
        asset_reader: Callable[[str], bytes],
        budget: dict[str, Any],
        heartbeat: Callable[[], bool],
    ) -> dict[str, Any]:
        """Render using trusted host-managed resources and return output metadata."""
        ...


def execute_render(
    renderer: Renderer,
    project: dict[str, Any],
    asset_reader: Callable[[str], bytes],
    budget: dict[str, Any],
    heartbeat: Callable[[], bool],
) -> dict[str, Any]:
    """Invoke only an explicitly injected renderer with validated limits."""
    normalized = validate_render_budget(budget)
    if not callable(asset_reader) or not callable(heartbeat):
        raise ValueError("Asset reader and heartbeat callbacks are required.")
    if project.get("total_duration_seconds", 0) > normalized["max_duration_seconds"]:
        raise ValueError("Project duration exceeds the render budget.")
    if not heartbeat():
        raise RuntimeError("Render job lease was lost before execution.")
    deadline = time.monotonic() + normalized["max_wall_seconds"]

    def guarded_heartbeat() -> bool:
        if time.monotonic() >= deadline:
            raise TimeoutError("Render exceeded its wall-clock budget.")
        if not heartbeat():
            return False
        return time.monotonic() < deadline

    result = renderer.render(project, asset_reader, normalized, guarded_heartbeat)
    if time.monotonic() >= deadline:
        raise TimeoutError("Render exceeded its wall-clock budget.")
    if not isinstance(result, dict):
        raise TypeError("Renderer result must be a dictionary.")
    size = result.get("output_bytes")
    if not isinstance(size, int) or isinstance(size, bool) or not 0 <= size <= normalized["max_output_bytes"]:
        raise ValueError("Renderer output exceeds the configured size limit.")
    return result
