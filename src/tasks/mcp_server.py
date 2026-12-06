"""MCP server exposing narrowly scoped Saqlain workspace metadata tools.

Run from the repository root with: python -m src.tasks.mcp_server
The server uses stdio. Do not print to stdout; it is the MCP protocol stream.
"""
from __future__ import annotations

import base64
import json
import os
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from mcp.server import MCPServer
from mcp.types import ToolAnnotations

from src.agents.registry import AgentRegistry
from src.agents.dispatch import is_executable_agent
from src.approvals.store import ApprovalStore
from src.jobs.sqlite_queue import SQLiteJobQueue
from src.memory.store import MemoryStore
from src.files.store import WorkspaceFileStore
from src.browser.controller import BrowserController, BrowserPolicy
from src.coding.workspace import CodingWorkspace
from src.video.projects import VideoProjectStore
from src.video.assets import MediaAssetStore
from src.video.outputs import RenderOutputStore
from src.multimodal import PerceptionService, VoiceLibraryStore, build_local_provider_router, build_local_video_extractor, enqueue_storyboard_image_generation
from src.video.render_queue import enqueue_video_render
from src.tasks.store import TaskStore, VALID_STATUSES

server = MCPServer("saqlain-workspace")
_browser: BrowserController | None = None
_coding_workspace: CodingWorkspace | None = None
_perception_instance: PerceptionService | None = None


def configure_coding_workspace(root: str) -> None:
    """Configure a trusted, existing project directory for read-only coding tools."""
    global _coding_workspace
    _coding_workspace = CodingWorkspace(root)


def configure_browser_adapter(adapter) -> None:
    """Inject a trusted browser runtime from the hosting process."""
    global _browser
    domains = tuple(item.strip().lower() for item in os.environ.get("BROWSER_ALLOWED_DOMAINS", "").split(",") if item.strip())
    _browser = BrowserController(adapter, BrowserPolicy(allowed_domains=domains))


def _actor_id() -> str:
    """Read the server-configured identity for this dedicated MCP process."""
    actor_id = os.environ.get("SAQLAIN_ACTOR_ID", "system:legacy").strip()
    if not actor_id or len(actor_id) > 120:
        raise RuntimeError("SAQLAIN_ACTOR_ID must be a non-empty ID of at most 120 characters.")
    return actor_id


def _path(env_name: str, default_name: str) -> str:
    configured = os.environ.get(env_name)
    if configured is not None:
        path = Path(configured).expanduser()
        if not path.is_absolute():
            raise ValueError(f"{env_name} must be an absolute path.")
        return str(path)
    root = Path(os.environ.get("SAQLAIN_DATA_DIR", str(_REPO_ROOT / "data"))).expanduser()
    if not root.is_absolute():
        raise ValueError("SAQLAIN_DATA_DIR must be an absolute path.")
    return str(root / default_name)


def _store() -> TaskStore:
    return TaskStore(_path("TASK_STORE_PATH", "tasks.json"))


def _agents() -> AgentRegistry:
    return AgentRegistry(_path("AGENT_REGISTRY_PATH", "agents.json"))


def _approvals() -> ApprovalStore:
    return ApprovalStore(_path("APPROVAL_STORE_PATH", "approvals.json"))


def _jobs() -> SQLiteJobQueue:
    return SQLiteJobQueue(_path("JOB_QUEUE_PATH", "jobs.sqlite3"))


def _memory() -> MemoryStore:
    return MemoryStore(_path("MEMORY_STORE_PATH", "memory.json"))


def _files() -> WorkspaceFileStore:
    return WorkspaceFileStore(_path("WORKSPACE_FILES_ROOT", "workspace-files"))


def _video_projects() -> VideoProjectStore:
    return VideoProjectStore(_path("VIDEO_PROJECTS_PATH", "video-projects.json"))


def _media_assets() -> MediaAssetStore:
    return MediaAssetStore(_path("MEDIA_ASSETS_ROOT", "media-assets"))

def _voice_library() -> VoiceLibraryStore:
    return VoiceLibraryStore(_path("VOICE_LIBRARY_PATH", "voice-library.json"), _media_assets())

def _voice_library() -> VoiceLibraryStore:
    return VoiceLibraryStore(_path("VOICE_LIBRARY_PATH", "voice-library.json"), _media_assets())


def _render_outputs() -> RenderOutputStore:
    return RenderOutputStore(_path("RENDER_OUTPUTS_ROOT", "render-outputs"))

def configure_perception_service(service: PerceptionService) -> None:
    """Inject a trusted, owner-scoped perception service from the host process."""
    global _perception_instance
    if not isinstance(service, PerceptionService):
        raise TypeError("A PerceptionService instance is required.")
    _perception_instance = service


def _perception_service() -> PerceptionService:
    global _perception_instance
    if _perception_instance is None:
        _perception_instance = PerceptionService(_media_assets(), build_local_provider_router(), build_local_video_extractor())
    return _perception_instance


@server.tool(title="List workspace tasks",
             annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False))
def list_workspace_tasks() -> str:
    """List task records from the Saqlain AI Cloud OS workspace."""
    return json.dumps({"tasks": _store().list_tasks(owner_id=_actor_id())}, ensure_ascii=False)


@server.tool(title="Get workspace task",
             annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False))
def get_workspace_task(task_id: str) -> str:
    """Retrieve one workspace task using its exact task ID."""
    task = _store().get_task(task_id, owner_id=_actor_id())
    if task is None:
        return json.dumps({"error": "task_not_found"})
    return json.dumps({"task": task}, ensure_ascii=False)


@server.tool(title="Create workspace task",
             annotations=ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False))
def create_workspace_task(title: str, description: str = "") -> str:
    """Create a queued task record. This does not execute an agent or command."""
    task = _store().create_task(title, description, owner_id=_actor_id())
    return json.dumps({"task": task}, ensure_ascii=False)


@server.tool(title="Update workspace task status",
             annotations=ToolAnnotations(destructive_hint=False, idempotent_hint=True, open_world_hint=False))
def update_workspace_task_status(task_id: str, status: str) -> str:
    """Update a task lifecycle label; this does not start or stop execution."""
    if status not in VALID_STATUSES:
        return json.dumps({"error": "invalid_status", "allowed_statuses": sorted(VALID_STATUSES)})
    task = _store().update_status(task_id, status, owner_id=_actor_id())
    if task is None:
        return json.dumps({"error": "task_not_found"})
    return json.dumps({"task": task}, ensure_ascii=False)


@server.tool(title="Enqueue assigned workspace task",
             annotations=ToolAnnotations(destructive_hint=False, idempotent_hint=True, open_world_hint=False))
def enqueue_assigned_workspace_task(task_id: str, approval_id: str = "") -> str:
    """Queue an assigned task; OpenCode requires a matching one-time approval."""
    actor_id = _actor_id()
    task = _store().get_task(task_id, owner_id=actor_id)
    if task is None:
        return json.dumps({"error": "task_not_found"})
    if task.get("status") != "queued":
        return json.dumps({"error": "task_not_queued"})
    agent_id = task.get("assigned_agent_id")
    agent = next((row for row in _agents().list_agents(owner_id=actor_id) if row.get("id") == agent_id), None)
    if agent is None:
        return json.dumps({"error": "task_agent_not_registered"})
    if agent.get("state") not in {"configured", "online"}:
        return json.dumps({"error": "task_agent_not_ready"})
    payload = {
        "task_id": task["id"], "title": task["title"],
        "description": task["description"], "agent_id": agent_id,
    }
    if is_executable_agent(agent):
        expected = f"Execute task {task['id']} with agent {agent_id}"
        approval = _approvals().get(approval_id, owner_id=actor_id) if approval_id else None
        if approval is None or approval.get("status") != "approved" or approval.get("action") != "execute_task" or approval.get("summary") != expected:
            return json.dumps({"error": "agent_execution_approval_required"})
        payload["approval_id"] = approval_id
    job = _jobs().enqueue(task["id"], agent_id, payload, owner_id=actor_id)
    return json.dumps({"job": job}, ensure_ascii=False)

@server.tool(title="List workspace jobs",
             annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False))
def list_workspace_jobs(status: str = "", limit: int = 100) -> str:
    """List persistent queue metadata; this does not inspect or execute workers."""
    jobs = _jobs().list_jobs(status or None, limit, owner_id=_actor_id())
    return json.dumps({"jobs": jobs}, ensure_ascii=False)


@server.tool(title="List registered agents",
             annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False))
def list_workspace_agents() -> str:
    """List agent metadata and recorded states; no live health probe is performed."""
    return json.dumps({"agents": _agents().list_agents(owner_id=_actor_id())}, ensure_ascii=False)


@server.tool(title="Create approval request",
             annotations=ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False))
def create_approval_request(action: str, summary: str, ttl_minutes: int = 30) -> str:
    """Create a pending approval owned/requested by this server-configured actor."""
    actor_id = _actor_id()
    record = _approvals().create(action, summary, actor_id, ttl_minutes, owner_id=actor_id)
    return json.dumps({"approval": record}, ensure_ascii=False)


@server.tool(title="List pending approval requests",
             annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False))
def list_pending_approval_requests() -> str:
    """List unexpired pending approvals. Decisions remain a separate human-authenticated operation."""
    return json.dumps({"approvals": _approvals().list_pending(owner_id=_actor_id())}, ensure_ascii=False)


@server.tool(title="Save workspace memory",
             annotations=ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False))
def save_workspace_memory(title: str, content: str, category: str = "note") -> str:
    """Persist an explicit workspace note for this server-configured actor."""
    record = _memory().save(_actor_id(), title, content, category)
    return json.dumps({"memory": record}, ensure_ascii=False)


@server.tool(title="Search workspace memory",
             annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False))
def search_workspace_memory(query: str, limit: int = 20) -> str:
    """Search this actor's saved workspace notes by title, content or category."""
    rows = _memory().search(_actor_id(), query, limit)
    return json.dumps({"memories": rows}, ensure_ascii=False)


@server.tool(title="List workspace memories",
             annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False))
def list_workspace_memories(limit: int = 100) -> str:
    """List the most recently saved notes belonging to this actor."""
    rows = _memory().list_memories(_actor_id(), limit)
    return json.dumps({"memories": rows}, ensure_ascii=False)


@server.tool(title="Delete workspace memory",
             annotations=ToolAnnotations(destructive_hint=True, idempotent_hint=True, open_world_hint=False))
def delete_workspace_memory(memory_id: str) -> str:
    """Delete one memory only when it belongs to this server-configured actor."""
    deleted = _memory().delete(_actor_id(), memory_id)
    return json.dumps({"deleted": deleted})


@server.tool(title="Save workspace file",
             annotations=ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False))
def save_workspace_file(filename: str, content: str) -> str:
    """Save a bounded UTF-8 text file in this actor's private workspace."""
    record = _files().save(_actor_id(), filename, content)
    return json.dumps({"file": record}, ensure_ascii=False)


@server.tool(title="List workspace files",
             annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False))
def list_workspace_files(limit: int = 100) -> str:
    """List files belonging to this server-configured actor."""
    rows = _files().list_files(_actor_id(), limit)
    return json.dumps({"files": rows}, ensure_ascii=False)


@server.tool(title="Read workspace file",
             annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False))
def read_workspace_file(file_id: str) -> str:
    """Read one file by opaque ID; filesystem paths are never accepted."""
    result = _files().read(_actor_id(), file_id)
    if result is None:
        return json.dumps({"error": "file_not_found"})
    return json.dumps(result, ensure_ascii=False)


@server.tool(title="Delete workspace file",
             annotations=ToolAnnotations(destructive_hint=True, idempotent_hint=True, open_world_hint=False))
def delete_workspace_file(file_id: str) -> str:
    """Delete one file only when it belongs to this server-configured actor."""
    deleted = _files().delete(_actor_id(), file_id)
    return json.dumps({"deleted": deleted})


@server.tool(title="Navigate browser",
             annotations=ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=True))
def browser_navigate(url: str) -> str:
    """Navigate the injected browser to a public HTTPS URL."""
    if _browser is None:
        return json.dumps({"error": "browser_runtime_unavailable"})
    result = _browser.navigate(url)
    return json.dumps(result, ensure_ascii=False)


@server.tool(title="Read browser page",
             annotations=ToolAnnotations(read_only_hint=True, open_world_hint=True))
def browser_read_page(max_chars: int = 20000) -> str:
    """Read bounded visible page text from the current browser tab."""
    if _browser is None:
        return json.dumps({"error": "browser_runtime_unavailable"})
    result = _browser.read_page(max_chars)
    return json.dumps(result, ensure_ascii=False)


@server.tool(title="Click browser element",
             annotations=ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=True))
def browser_click(selector: str) -> str:
    """Click a page element using a CSS selector; navigation is revalidated."""
    if _browser is None:
        return json.dumps({"error": "browser_runtime_unavailable"})
    result = _browser.click(selector)
    return json.dumps(result, ensure_ascii=False)


@server.tool(title="Fill browser field",
             annotations=ToolAnnotations(destructive_hint=False, idempotent_hint=True, open_world_hint=True))
def browser_fill(selector: str, value: str) -> str:
    """Fill a page field; submission is a separate action and is not exposed."""
    if _browser is None:
        return json.dumps({"error": "browser_runtime_unavailable"})
    result = _browser.fill(selector, value)
    return json.dumps(result, ensure_ascii=False)


@server.tool(title="Inspect project source file",
             annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False))
def inspect_project_file(path: str) -> str:
    """Read one allowed source/config/document file under the configured coding workspace."""
    if _coding_workspace is None:
        return json.dumps({"error": "coding_workspace_unavailable"})
    result = _coding_workspace.inspect_file(path)
    return json.dumps(result, ensure_ascii=False)


@server.tool(title="Propose project file edit",
             annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False))
def propose_project_edit(path: str, new_content: str) -> str:
    """Generate a bounded unified diff for human review; never writes the file."""
    if _coding_workspace is None:
        return json.dumps({"error": "coding_workspace_unavailable"})
    result = _coding_workspace.propose_edit(path, new_content)
    return json.dumps(result, ensure_ascii=False)




def _voice_profiles_owned(owner_id: str, scenes: list) -> bool:
    # Preserve compatibility with other TTS backends unless MOSS is explicitly enabled.
    if os.environ.get("SAQLAIN_TTS_ENABLED", "0").strip().lower() not in {"1", "true", "yes", "on"}:
        return True
    try:
        for scene in scenes:
            if not isinstance(scene, dict):
                continue
            profile_id = scene.get("voice_profile")
            if profile_id and profile_id != "default" and _voice_library().get(owner_id, profile_id) is None:
                return False
        return True
    except (OSError, RuntimeError, ValueError):
        return False


@server.tool(title="Create voice profile",
             annotations=ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False))
def create_voice_profile(
    name: str,
    reference_asset_id: str,
    reference_transcript: str,
    language: str = "",
    instructions: str = "",
    voice: str = "default",
) -> str:
    """Create a private reusable MOSS voice profile from an owned audio sample and its transcript."""
    try:
        profile = _voice_library().create(
            _actor_id(), name, reference_asset_id, reference_transcript,
            language=language or None, instructions=instructions or None, voice=voice,
        )
    except LookupError:
        return json.dumps({"error": "voice_reference_not_found_or_not_owned"})
    except ValueError as exc:
        return json.dumps({"error": "invalid_voice_profile", "detail": str(exc)})
    except (OSError, RuntimeError):
        return json.dumps({"error": "voice_library_unavailable"})
    return json.dumps({"profile": profile}, ensure_ascii=False)


@server.tool(title="List voice profiles",
             annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False))
def list_voice_profiles() -> str:
    """List the current actor's private reusable voice profiles."""
    try:
        profiles = _voice_library().list_profiles(_actor_id())
    except (OSError, RuntimeError, ValueError):
        return json.dumps({"error": "voice_library_unavailable"})
    return json.dumps({"profiles": profiles}, ensure_ascii=False)


@server.tool(title="Delete voice profile",
             annotations=ToolAnnotations(destructive_hint=True, idempotent_hint=True, open_world_hint=False))
def delete_voice_profile(profile_id: str) -> str:
    """Delete a voice profile only when no owned storyboard scene still references it."""
    owner_id = _actor_id()
    try:
        projects = _video_projects().list_projects(owner_id)
        if any(scene.get("voice_profile") == profile_id
               for project in projects for scene in project.get("scenes", [])):
            return json.dumps({"error": "voice_profile_in_use_by_video_project"})
        deleted = _voice_library().delete(owner_id, profile_id)
    except (OSError, RuntimeError, ValueError):
        return json.dumps({"error": "voice_library_unavailable"})
    return json.dumps({"deleted": deleted})


@server.tool(title="Update video storyboard",
             annotations=ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False))
def update_video_project(project_id: str, title: str, aspect_ratio: str, scenes_json: str) -> str:
    """Replace an owned storyboard after validating scenes, voice profile IDs and media references."""
    try:
        scenes = json.loads(scenes_json)
    except (TypeError, json.JSONDecodeError):
        return json.dumps({"error": "invalid_scenes_json"})
    owner_id = _actor_id()
    if not isinstance(scenes, list):
        return json.dumps({"error": "invalid_scenes_json"})
    if not _voice_profiles_owned(owner_id, scenes):
        return json.dumps({"error": "voice_profile_not_found_or_not_owned"})
    try:
        project = _video_projects().update(owner_id, project_id, title, aspect_ratio, scenes)
    except ValueError as exc:
        return json.dumps({"error": "invalid_video_project", "detail": str(exc)})
    except (OSError, RuntimeError):
        return json.dumps({"error": "video_projects_unavailable"})
    if project is None:
        return json.dumps({"error": "video_project_not_found"})
    return json.dumps({"project": project}, ensure_ascii=False)




@server.tool(title="Create video project",
             annotations=ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False))
def create_video_project(title: str, aspect_ratio: str, scenes_json: str) -> str:
    """Create a validated storyboard. scenes_json is a JSON array of scene objects."""
    try:
        scenes = json.loads(scenes_json)
    except (TypeError, json.JSONDecodeError):
        return json.dumps({"error": "invalid_scenes_json"})
    if not isinstance(scenes, list):
        return json.dumps({"error": "invalid_scenes_json"})
    owned_assets = {row["id"] for row in _media_assets().list_assets(_actor_id(), limit=200)}
    owner_id = _actor_id()
    for scene in scenes:
        if isinstance(scene, dict):
            references = scene.get("asset_ids", [])
            if not isinstance(references, list) or any(asset_id not in owned_assets for asset_id in references):
                return json.dumps({"error": "media_asset_not_found_or_not_owned"})
    if not _voice_profiles_owned(owner_id, scenes):
        return json.dumps({"error": "voice_profile_not_found_or_not_owned"})
    record = _video_projects().create(owner_id, title, aspect_ratio, scenes)
    return json.dumps({"project": record}, ensure_ascii=False)


@server.tool(title="List video projects",
             annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False))
def list_video_projects(limit: int = 50) -> str:
    """List storyboard metadata owned by this workspace actor."""
    rows = _video_projects().list_projects(_actor_id(), limit)
    return json.dumps({"projects": rows}, ensure_ascii=False)


@server.tool(title="Get video project",
             annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False))
def get_video_project(project_id: str) -> str:
    """Retrieve one owner-scoped storyboard by opaque project ID."""
    record = _video_projects().get(_actor_id(), project_id)
    if record is None:
        return json.dumps({"error": "video_project_not_found"})
    return json.dumps({"project": record}, ensure_ascii=False)



@server.tool(title="Queue video render",
             annotations=ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False))
def queue_video_render(project_id: str, budget_json: str = "{}") -> str:
    """Queue a render for an owned storyboard; a configured renderer worker is still required."""
    try:
        budget = json.loads(budget_json)
    except (TypeError, json.JSONDecodeError):
        return json.dumps({"error": "invalid_render_budget_json"})
    if not isinstance(budget, dict):
        return json.dumps({"error": "invalid_render_budget_json"})
    try:
        job = enqueue_video_render(_jobs(), _video_projects(), _actor_id(), project_id, budget)
    except LookupError:
        return json.dumps({"error": "video_project_not_found"})
    except ValueError as exc:
        return json.dumps({"error": "invalid_render_request", "detail": str(exc)})
    return json.dumps({"job": job}, ensure_ascii=False)



@server.tool(title="Queue storyboard scene image generation",
             annotations=ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False))
def queue_storyboard_scene_image_generation(
    project_id: str,
    scene_number: int,
    prompt_override: str = "",
    negative_prompt: str = "",
    seed: int = -1,
) -> str:
    """Queue a local ComfyUI image for one owned storyboard scene."""
    if os.environ.get("SAQLAIN_IMAGE_ENABLED", "0").strip().lower() not in {"1", "true", "yes", "on"}:
        return json.dumps({"error": "image_generation_not_configured"})
    try:
        job = enqueue_storyboard_image_generation(
            _jobs(), _video_projects(), _actor_id(), project_id, scene_number,
            prompt_override=prompt_override or None,
            negative_prompt=negative_prompt,
            seed=None if seed == -1 else seed,
        )
    except LookupError:
        return json.dumps({"error": "video_project_not_found"})
    except IndexError:
        return json.dumps({"error": "scene_number_out_of_range"})
    except ValueError as exc:
        return json.dumps({"error": "invalid_image_generation_request", "detail": str(exc)})
    return json.dumps({"job": job}, ensure_ascii=False)


@server.tool(title="List rendered video outputs",
             annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False))
def list_render_outputs(limit: int = 50) -> str:
    """List private render output metadata for this actor; never returns raw video bytes."""
    rows = _render_outputs().list_outputs(_actor_id(), limit)
    return json.dumps({"outputs": rows}, ensure_ascii=False)



@server.tool(title="List configured multimodal models",
             annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False))
def list_multimodal_providers() -> str:
    """List locally configured model IDs and their declared perception capabilities."""
    return json.dumps({"providers": _perception_service().router.available()}, ensure_ascii=False)


@server.tool(title="Understand image asset",
             annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False))
def analyze_image_asset(asset_id: str, prompt: str = "Describe this image accurately.") -> str:
    """Analyse an owned private image asset using a configured local vision model."""
    try:
        result = _perception_service().analyze_image(_actor_id(), asset_id, prompt)
    except LookupError:
        return json.dumps({"error": "media_asset_not_found_or_not_owned"})
    except (ValueError, RuntimeError) as exc:
        return json.dumps({"error": "image_perception_unavailable", "detail": str(exc)})
    return json.dumps({
        "provider_id": result.provider_id, "model_id": result.model_id,
        "analysis": result.text, "warnings": result.warnings,
    }, ensure_ascii=False)


@server.tool(title="Transcribe audio asset",
             annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False))
def transcribe_audio_asset(asset_id: str, prompt: str = "Transcribe the speech accurately.") -> str:
    """Transcribe an owned private audio asset using the configured specialist ASR model."""
    try:
        result = _perception_service().analyze_audio(_actor_id(), asset_id, prompt, transcribe=True)
    except LookupError:
        return json.dumps({"error": "media_asset_not_found_or_not_owned"})
    except (ValueError, RuntimeError) as exc:
        return json.dumps({"error": "audio_transcription_unavailable", "detail": str(exc)})
    return json.dumps({
        "provider_id": result.provider_id, "model_id": result.model_id,
        "transcript": result.transcript or result.text, "warnings": result.warnings,
    }, ensure_ascii=False)


@server.tool(title="Understand audio asset",
             annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False))
def understand_audio_asset(asset_id: str, prompt: str = "Describe the sounds and events in this audio.") -> str:
    """Analyse sounds and non-speech audio events using a configured local omni model."""
    try:
        result = _perception_service().analyze_audio(_actor_id(), asset_id, prompt, transcribe=False)
    except LookupError:
        return json.dumps({"error": "media_asset_not_found_or_not_owned"})
    except (ValueError, RuntimeError) as exc:
        return json.dumps({"error": "audio_understanding_unavailable", "detail": str(exc)})
    return json.dumps({
        "provider_id": result.provider_id, "model_id": result.model_id,
        "analysis": result.text, "warnings": result.warnings,
    }, ensure_ascii=False)


@server.tool(title="Understand uploaded video asset",
             annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False))
def analyze_video_asset(asset_id: str, prompt: str = "Summarize the video, its events and sounds.") -> str:
    """Analyse an owned uploaded video with a local video-capable multimodal model."""
    try:
        result = _perception_service().analyze_video(_actor_id(), asset_id, prompt)
    except LookupError:
        return json.dumps({"error": "media_asset_not_found_or_not_owned"})
    except (ValueError, RuntimeError) as exc:
        return json.dumps({"error": "video_perception_unavailable", "detail": str(exc)})
    return json.dumps({
        "provider_id": result.provider_id, "model_id": result.model_id,
        "analysis": result.text, "warnings": result.warnings,
    }, ensure_ascii=False)


@server.tool(title="Upload media asset",
             annotations=ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False))
def upload_media_asset(filename: str, mime_type: str, content_base64: str) -> str:
    """Store a base64 image/audio/video asset privately; maximum 5 MB."""
    record = _media_assets().save_base64(_actor_id(), filename, mime_type, content_base64)
    return json.dumps({"asset": record}, ensure_ascii=False)


@server.tool(title="List media assets",
             annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False))
def list_media_assets(limit: int = 100) -> str:
    """List private media asset metadata for this workspace actor."""
    rows = _media_assets().list_assets(_actor_id(), limit)
    return json.dumps({"assets": rows}, ensure_ascii=False)


@server.tool(title="Read media asset",
             annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False))
def read_media_asset(asset_id: str) -> str:
    """Read a private asset as base64 after owner and integrity checks."""
    result = _media_assets().read_bytes(_actor_id(), asset_id)
    if result is None:
        return json.dumps({"error": "media_asset_not_found"})
    record, raw = result
    return json.dumps({"asset": record, "content_base64": base64.b64encode(raw).decode("ascii")})


@server.tool(title="Delete media asset",
             annotations=ToolAnnotations(destructive_hint=True, idempotent_hint=True, open_world_hint=False))
def delete_media_asset(asset_id: str) -> str:
    """Delete a private media asset unless a saved voice profile still references it."""
    owner_id = _actor_id()
    try:
        if any(profile.get("reference_asset_id") == asset_id
               for profile in _voice_library().list_profiles(owner_id)):
            return json.dumps({"error": "media_asset_in_use_by_voice_profile"})
    except (OSError, RuntimeError, ValueError):
        return json.dumps({"error": "voice_library_unavailable"})
    deleted = _media_assets().delete(owner_id, asset_id)
    return json.dumps({"deleted": deleted})


if __name__ == "__main__":
    server.run(transport="stdio")
