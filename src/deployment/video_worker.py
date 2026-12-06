"""Reference persistent video worker factory.

This module is trusted deployment code loaded by src.jobs.runner. It only
constructs the local FFmpeg renderer, opt-in MOSS-TTS adapter and optional ComfyUI image generator; it
does not install FFmpeg, download model weights, launch model servers, or
register public endpoints.
"""
from __future__ import annotations

import os
import socket
from pathlib import Path

from src.agents.registry import AgentRegistry
from src.jobs.sqlite_queue import SQLiteJobQueue
from src.jobs.supervisor import WorkerSupervisor
from src.jobs.worker import Worker
from src.multimodal.config import build_local_ffmpeg_renderer, build_local_storyboard_image_generator
from src.multimodal.image_generation import QueuedStoryboardImageAdapter
from src.video.assets import MediaAssetStore
from src.video.outputs import RenderOutputStore
from src.video.projects import VideoProjectStore
from src.video.render_queue import QueuedVideoRenderAdapter
from src.tasks.store import TaskStore


def _data_path(env_name: str, default_name: str, root: Path) -> Path:
    raw = os.environ.get(env_name)
    path = Path(raw).expanduser() if raw else root / default_name
    if not path.is_absolute():
        raise ValueError(f"{env_name} must be an absolute path.")
    return path


def build_supervisor() -> WorkerSupervisor:
    """Build one trusted worker that processes owner-scoped video render jobs."""
    raw_root = os.environ.get("SAQLAIN_DATA_DIR", "/var/lib/saqlain-ai-cloud-os")
    root = Path(raw_root).expanduser()
    if not root.is_absolute():
        raise ValueError("SAQLAIN_DATA_DIR must be an absolute path.")
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    if os.name == "posix":
        os.chmod(root, 0o700)

    queue = SQLiteJobQueue(_data_path("JOB_QUEUE_PATH", "jobs.sqlite3", root))
    agents = AgentRegistry(_data_path("AGENT_REGISTRY_PATH", "agents.json", root))
    tasks = TaskStore(_data_path("TASK_STORE_PATH", "tasks.json", root))
    projects = VideoProjectStore(_data_path("VIDEO_PROJECTS_PATH", "video-projects.json", root))
    assets = MediaAssetStore(_data_path("MEDIA_ASSETS_ROOT", "media-assets", root))
    outputs = RenderOutputStore(_data_path("RENDER_OUTPUTS_ROOT", "render-outputs", root))

    # The API/MCP process and this worker must point at the same persistent
    # voice-library file and media asset root.
    env = dict(os.environ)
    env["VOICE_LIBRARY_PATH"] = str(_data_path("VOICE_LIBRARY_PATH", "voice-library.json", root))
    renderer = build_local_ffmpeg_renderer(
        assets,
        env,
        ffmpeg_binary=os.environ.get("FFMPEG_BINARY", "ffmpeg"),
    )
    render_adapter = QueuedVideoRenderAdapter(projects, assets, outputs, renderer)
    adapters = {"video-renderer": render_adapter}
    image_generator = build_local_storyboard_image_generator(projects, assets, env)
    if image_generator is not None:
        adapters["storyboard-image-generator"] = QueuedStoryboardImageAdapter(image_generator)

    worker_id = os.environ.get("SAQLAIN_WORKER_ID", socket.gethostname() or "video-worker")
    worker = Worker(
        queue,
        agents,
        adapters,
        worker_id,
        lease_seconds=int(os.environ.get("SAQLAIN_WORKER_LEASE_SECONDS", "3600")),
        tasks=tasks,
    )
    return WorkerSupervisor(
        worker,
        idle_poll_seconds=float(os.environ.get("SAQLAIN_WORKER_IDLE_POLL_SECONDS", "2")),
    )
