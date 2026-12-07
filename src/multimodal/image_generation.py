"""Local ComfyUI image generation and owner-scoped storyboard attachment."""
from __future__ import annotations

import base64
import copy
import json
import re
import secrets
import time
import uuid
from dataclasses import dataclass
from pathlib import PurePosixPath
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request
from typing import Any, Callable

from src.multimodal.providers.openai_compatible import (
    _local_base_url,
    _open_local,
    _validate_api_key,
)
from src.video.assets import MediaAssetStore
from src.video.projects import VideoProjectStore
from src.jobs.sqlite_queue import SQLiteJobQueue

_MAX_WORKFLOW_BYTES = 2_000_000
_MAX_JSON_RESPONSE_BYTES = 2_000_000
_MAX_IMAGE_RESPONSE_BYTES = 5_000_000
_MAX_PROMPT_LENGTH = 4_000
_PROMPT_ID_RE = re.compile(r"^[0-9a-fA-F-]{16,64}$")
_FILENAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._ -]{0,240}$")
_SUBFOLDER_PART_RE = re.compile(r"^[A-Za-z0-9._ -]{1,100}$")


@dataclass(frozen=True)
class GeneratedImage:
    model_id: str
    prompt_id: str
    seed: int | None
    mime_type: str
    image_bytes: bytes


class ComfyUIImageProvider:
    """Submit a trusted ComfyUI API workflow to a local-only ComfyUI server.

    The workflow template and node mappings are deployment-owned configuration.
    Telegram/MCP payloads can only supply prompt text, dimensions and seed;
    they cannot inject nodes, paths, URLs, extensions or executable arguments.
    """

    def __init__(
        self,
        workflow_template: dict[str, Any],
        *,
        prompt_node_id: str,
        model_id: str = "black-forest-labs/FLUX.1-schnell",
        base_url: str = "http://127.0.0.1:8188",
        api_key: str | None = None,
        prompt_input: str = "text",
        negative_prompt_node_id: str | None = None,
        negative_prompt_input: str = "text",
        size_node_id: str | None = None,
        width_input: str = "width",
        height_input: str = "height",
        seed_node_id: str | None = None,
        seed_input: str = "seed",
        timeout_seconds: int = 900,
        poll_interval_seconds: float = 1.0,
    ):
        if not isinstance(workflow_template, dict) or not workflow_template:
            raise ValueError("A non-empty ComfyUI API workflow template is required.")
        encoded = json.dumps(workflow_template, separators=(",", ":")).encode("utf-8")
        if len(encoded) > _MAX_WORKFLOW_BYTES:
            raise ValueError("ComfyUI workflow template is too large.")
        if not isinstance(model_id, str) or not model_id.strip() or len(model_id) > 200:
            raise ValueError("A valid image model identifier is required.")
        if not isinstance(timeout_seconds, int) or isinstance(timeout_seconds, bool) or not 1 <= timeout_seconds <= 3600:
            raise ValueError("ComfyUI timeout must be between 1 and 3600 seconds.")
        if not isinstance(poll_interval_seconds, (int, float)) or isinstance(poll_interval_seconds, bool) or not 0.1 <= poll_interval_seconds <= 10:
            raise ValueError("ComfyUI poll interval must be between 0.1 and 10 seconds.")
        self.workflow_template = copy.deepcopy(workflow_template)
        self.prompt_node_id = self._node_id(prompt_node_id, "prompt")
        self.negative_prompt_node_id = self._node_id(negative_prompt_node_id, "negative prompt", optional=True)
        self.size_node_id = self._node_id(size_node_id, "size", optional=True)
        self.seed_node_id = self._node_id(seed_node_id, "seed", optional=True)
        self.prompt_input = self._input_name(prompt_input)
        self.negative_prompt_input = self._input_name(negative_prompt_input)
        self.width_input = self._input_name(width_input)
        self.height_input = self._input_name(height_input)
        self.seed_input = self._input_name(seed_input)
        self.model_id = model_id.strip()
        self.base_url = _local_base_url(base_url)
        self.api_key = _validate_api_key(api_key)
        self.timeout_seconds = timeout_seconds
        self.poll_interval_seconds = float(poll_interval_seconds)
        self._validate_node(self.prompt_node_id, self.prompt_input)
        if self.negative_prompt_node_id:
            self._validate_node(self.negative_prompt_node_id, self.negative_prompt_input)
        if self.size_node_id:
            self._validate_node(self.size_node_id, self.width_input)
            self._validate_node(self.size_node_id, self.height_input)
        if self.seed_node_id:
            self._validate_node(self.seed_node_id, self.seed_input)

    @staticmethod
    def _node_id(value: str | None, label: str, optional: bool = False) -> str | None:
        if optional and value is None:
            return None
        if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,12}", value):
            raise ValueError(f"ComfyUI {label} node ID must be a numeric string.")
        return value

    @staticmethod
    def _input_name(value: str) -> str:
        if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", value):
            raise ValueError("ComfyUI workflow input names must be simple identifiers.")
        return value

    def _validate_node(self, node_id: str, input_name: str) -> None:
        node = self.workflow_template.get(node_id)
        if not isinstance(node, dict) or not isinstance(node.get("inputs"), dict):
            raise ValueError(f"ComfyUI workflow node {node_id} is missing or invalid.")
        if input_name not in node["inputs"]:
            raise ValueError(f"ComfyUI workflow node {node_id} has no input named {input_name}.")

    def _request(
        self,
        method: str,
        path: str,
        *,
        payload: dict[str, Any] | None = None,
        query: dict[str, str] | None = None,
        response_limit: int = _MAX_JSON_RESPONSE_BYTES,
    ) -> tuple[bytes, str]:
        url = self.base_url + path
        if query:
            url += "?" + urlencode(query)
        headers = {"Accept": "application/json"}
        data = None
        if payload is not None:
            data = json.dumps(payload, separators=(",", ":")).encode("utf-8")
            headers["Content-Type"] = "application/json"
        if self.api_key:
            headers["Authorization"] = "Bearer " + self.api_key
        request = Request(url, data=data, headers=headers, method=method)
        try:
            with _open_local(request, timeout=min(self.timeout_seconds, 30)) as response:
                raw = response.read(response_limit + 1)
                content_type = response.headers.get("Content-Type", "") if getattr(response, "headers", None) else ""
        except (HTTPError, URLError, TimeoutError, OSError) as exc:
            raise RuntimeError("Local ComfyUI request failed.") from exc
        if len(raw) > response_limit:
            raise RuntimeError("Local ComfyUI response exceeded its size limit.")
        return raw, content_type

    def _json_request(self, method: str, path: str, *, payload: dict[str, Any] | None = None) -> dict:
        raw, _content_type = self._request(method, path, payload=payload)
        try:
            value = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise RuntimeError("ComfyUI returned invalid JSON.") from exc
        if not isinstance(value, dict):
            raise RuntimeError("ComfyUI returned an unexpected response shape.")
        return value

    @staticmethod
    def _dimensions(width: int, height: int) -> None:
        for name, value in (("width", width), ("height", height)):
            if not isinstance(value, int) or isinstance(value, bool) or not 256 <= value <= 2048 or value % 16:
                raise ValueError(f"Image {name} must be a multiple of 16 between 256 and 2048.")

    @staticmethod
    def _image_type(raw: bytes) -> str:
        if raw.startswith(b"\x89PNG\r\n\x1a\n"):
            return "image/png"
        if raw.startswith(b"\xff\xd8\xff"):
            return "image/jpeg"
        if len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
            return "image/webp"
        raise RuntimeError("ComfyUI output is not a supported PNG, JPEG or WebP image.")

    @staticmethod
    def _safe_output_path(filename: Any, subfolder: Any, folder_type: Any) -> tuple[str, str]:
        if not isinstance(filename, str) or not _FILENAME_RE.fullmatch(filename) or filename in {".", ".."}:
            raise RuntimeError("ComfyUI returned an unsafe image filename.")
        if folder_type != "output":
            raise RuntimeError("ComfyUI image output must be in its output folder.")
        if not isinstance(subfolder, str) or len(subfolder) > 300:
            raise RuntimeError("ComfyUI returned an invalid output subfolder.")
        if subfolder:
            if subfolder in {".", ".."}:
                raise RuntimeError("ComfyUI returned an unsafe output subfolder.")
            parts = PurePosixPath(subfolder).parts
            if any(part in {"", ".", ".."} or not _SUBFOLDER_PART_RE.fullmatch(part) for part in parts):
                raise RuntimeError("ComfyUI returned an unsafe output subfolder.")
        return filename, subfolder

    def generate(
        self,
        prompt: str,
        *,
        negative_prompt: str = "",
        width: int = 720,
        height: int = 1280,
        seed: int | None = None,
        heartbeat: Callable[[], bool] | None = None,
    ) -> GeneratedImage:
        if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > _MAX_PROMPT_LENGTH:
            raise ValueError(f"Image prompt must contain 1–{_MAX_PROMPT_LENGTH} characters.")
        if not isinstance(negative_prompt, str) or len(negative_prompt) > _MAX_PROMPT_LENGTH:
            raise ValueError("Negative image prompt is too long.")
        self._dimensions(width, height)
        if self.seed_node_id:
            if seed is None:
                seed = secrets.randbelow(2**63)
            if not isinstance(seed, int) or isinstance(seed, bool) or not 0 <= seed < 2**63:
                raise ValueError("Image seed must be an integer between 0 and 2^63-1.")
        elif seed is not None:
            raise ValueError("A seed was supplied but the trusted ComfyUI workflow has no configured seed node.")
        alive = heartbeat or (lambda: True)
        workflow = copy.deepcopy(self.workflow_template)
        workflow[self.prompt_node_id]["inputs"][self.prompt_input] = prompt.strip()
        if self.negative_prompt_node_id:
            workflow[self.negative_prompt_node_id]["inputs"][self.negative_prompt_input] = negative_prompt
        if self.size_node_id:
            workflow[self.size_node_id]["inputs"][self.width_input] = width
            workflow[self.size_node_id]["inputs"][self.height_input] = height
        if self.seed_node_id:
            workflow[self.seed_node_id]["inputs"][self.seed_input] = seed

        client_id = str(uuid.uuid4())
        accepted = self._json_request("POST", "/prompt", payload={
            "prompt": workflow,
            "client_id": client_id,
        })
        if accepted.get("node_errors"):
            raise RuntimeError("ComfyUI rejected the configured workflow; check its node mapping and model installation.")
        prompt_id = accepted.get("prompt_id")
        if not isinstance(prompt_id, str) or not _PROMPT_ID_RE.fullmatch(prompt_id):
            raise RuntimeError("ComfyUI did not return a valid prompt ID.")

        deadline = time.monotonic() + self.timeout_seconds
        history_entry = None
        while time.monotonic() < deadline:
            if not alive():
                raise RuntimeError("Image generation job lease was lost while waiting for ComfyUI.")
            history = self._json_request("GET", "/history/" + quote(prompt_id, safe=""))
            history_entry = history.get(prompt_id)
            if history_entry is None and "outputs" in history:
                history_entry = history
            if isinstance(history_entry, dict):
                status = history_entry.get("status", {})
                status_str = status.get("status_str") if isinstance(status, dict) else None
                if status_str in {"error", "failed"}:
                    raise RuntimeError("ComfyUI image workflow failed.")
                if isinstance(status, dict) and status.get("completed") is True:
                    break
            time.sleep(min(self.poll_interval_seconds, max(0.0, deadline - time.monotonic())))
        else:
            raise TimeoutError("ComfyUI image generation exceeded its configured timeout.")

        outputs = history_entry.get("outputs") if isinstance(history_entry, dict) else None
        if not isinstance(outputs, dict):
            raise RuntimeError("ComfyUI completed without output metadata.")
        image_meta = next((
            image
            for node_output in outputs.values() if isinstance(node_output, dict)
            for image in node_output.get("images", []) if isinstance(image, dict)
        ), None)
        if image_meta is None:
            raise RuntimeError("ComfyUI workflow completed without producing an image.")
        filename, subfolder = self._safe_output_path(
            image_meta.get("filename"), image_meta.get("subfolder", ""), image_meta.get("type")
        )
        raw, _content_type = self._request(
            "GET", "/view",
            query={"filename": filename, "subfolder": subfolder, "type": "output"},
            response_limit=_MAX_IMAGE_RESPONSE_BYTES,
        )
        mime_type = self._image_type(raw)
        if not alive():
            raise RuntimeError("Image generation job lease was lost after ComfyUI returned the image.")
        return GeneratedImage(self.model_id, prompt_id, seed, mime_type, raw)


class StoryboardImageGenerator:
    """Generate and atomically attach one visual to an owner-scoped storyboard."""

    _SIZES = {
        "9:16": (720, 1280),
        "16:9": (1280, 720),
        "1:1": (1024, 1024),
        "4:5": (1024, 1280),
    }

    def __init__(
        self,
        projects: VideoProjectStore,
        assets: MediaAssetStore,
        provider: ComfyUIImageProvider,
    ):
        self.projects = projects
        self.assets = assets
        self.provider = provider

    def generate_scene_image(
        self,
        owner_id: str,
        project_id: str,
        scene_number: int,
        *,
        prompt_override: str | None = None,
        negative_prompt: str = "",
        seed: int | None = None,
        heartbeat: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        project = self.projects.get(owner_id, project_id)
        if project is None:
            raise LookupError("Video project not found.")
        if not isinstance(scene_number, int) or isinstance(scene_number, bool) or not 1 <= scene_number <= len(project["scenes"]):
            raise IndexError("Storyboard scene number is out of range.")
        scene = project["scenes"][scene_number - 1]
        prompt = prompt_override if prompt_override is not None else scene.get("visual_prompt", "")
        if not isinstance(prompt, str) or not prompt.strip():
            raise ValueError("The storyboard scene has no visual prompt.")
        width, height = self._SIZES[project["aspect_ratio"]]
        generated = self.provider.generate(
            prompt,
            negative_prompt=negative_prompt,
            width=width,
            height=height,
            seed=seed,
            heartbeat=heartbeat,
        )
        extension = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp"}[generated.mime_type]
        filename = f"project-{project_id[:8]}-scene-{scene_number}{extension}"
        record = self.assets.save_base64(
            owner_id,
            filename,
            generated.mime_type,
            base64.b64encode(generated.image_bytes).decode("ascii"),
        )
        try:
            updated = self.projects.attach_scene_asset(
                owner_id, project_id, scene_number, record["id"], replace_existing=True
            )
            if updated is None:
                raise LookupError("Video project not found.")
        except Exception:
            self.assets.delete(owner_id, record["id"])
            raise
        return {
            "project_id": project_id,
            "scene_number": scene_number,
            "asset": record,
            "model_id": generated.model_id,
            "prompt_id": generated.prompt_id,
            "seed": generated.seed,
            "project_updated_at": updated.get("updated_at"),
        }


def enqueue_storyboard_image_generation(
    queue: SQLiteJobQueue,
    projects: VideoProjectStore,
    owner_id: str,
    project_id: str,
    scene_number: int,
    *,
    prompt_override: str | None = None,
    negative_prompt: str = "",
    seed: int | None = None,
) -> dict[str, Any]:
    """Enqueue image generation using only an owner-checked storyboard ID."""
    project = projects.get(owner_id, project_id)
    if project is None:
        raise LookupError("Video project not found.")
    if not isinstance(scene_number, int) or isinstance(scene_number, bool) or not 1 <= scene_number <= len(project["scenes"]):
        raise IndexError("Storyboard scene number is out of range.")
    prompt = prompt_override if prompt_override is not None else project["scenes"][scene_number - 1].get("visual_prompt", "")
    if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > _MAX_PROMPT_LENGTH:
        raise ValueError("A non-empty image prompt of at most 4000 characters is required.")
    if not isinstance(negative_prompt, str) or len(negative_prompt) > _MAX_PROMPT_LENGTH:
        raise ValueError("Negative image prompt is too long.")
    if seed is not None and (
        not isinstance(seed, int) or isinstance(seed, bool) or not 0 <= seed < 2**63
    ):
        raise ValueError("Image seed must be an integer between 0 and 2^63-1.")
    return queue.enqueue(
        f"image:{project_id}:{scene_number}",
        "storyboard-image-generator",
        {
            "project_id": project_id,
            "scene_number": scene_number,
            "prompt_override": prompt,
            "negative_prompt": negative_prompt,
            "seed": seed,
        },
        owner_id=owner_id,
    )


class QueuedStoryboardImageAdapter:
    """Queue adapter; owner is injected by Worker from the authoritative job row."""

    def __init__(self, generator: StoryboardImageGenerator):
        self.generator = generator

    def execute(self, payload: dict[str, Any], heartbeat: Callable[[], bool]) -> dict[str, Any]:
        owner_id = payload.get("__job_owner_id")
        if not isinstance(owner_id, str) or not owner_id.strip():
            raise ValueError("Trusted image-generation owner context is missing.")
        return self.generator.generate_scene_image(
            owner_id,
            payload.get("project_id"),
            payload.get("scene_number"),
            prompt_override=payload.get("prompt_override"),
            negative_prompt=payload.get("negative_prompt", ""),
            seed=payload.get("seed"),
            heartbeat=heartbeat,
        )


class LocalAIImageProvider:
    """OpenAI-compatible LocalAI image generation adapter.

    Only the trusted LocalAI service endpoint is accepted. Responses must
    contain bounded base64 image bytes; remote image URLs are never fetched.
    """

    def __init__(
        self,
        model_id: str,
        *,
        base_url: str = "http://localai:8080",
        api_key: str | None = None,
        timeout_seconds: int = 900,
    ):
        if not isinstance(model_id, str) or not model_id.strip() or len(model_id) > 200:
            raise ValueError("A valid LocalAI image model identifier is required.")
        if not isinstance(timeout_seconds, int) or isinstance(timeout_seconds, bool) or not 1 <= timeout_seconds <= 3600:
            raise ValueError("LocalAI image timeout must be between 1 and 3600 seconds.")
        self.model_id = model_id.strip()
        self.base_url = _local_base_url(base_url)
        self.api_key = _validate_api_key(api_key)
        self.timeout_seconds = timeout_seconds

    def generate(
        self,
        prompt: str,
        *,
        negative_prompt: str = "",
        width: int = 720,
        height: int = 1280,
        seed: int | None = None,
        heartbeat: Callable[[], bool] | None = None,
    ) -> GeneratedImage:
        if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > _MAX_PROMPT_LENGTH:
            raise ValueError(f"Image prompt must contain 1–{_MAX_PROMPT_LENGTH} characters.")
        if not isinstance(negative_prompt, str) or len(negative_prompt) > _MAX_PROMPT_LENGTH:
            raise ValueError("Negative image prompt is too long.")
        ComfyUIImageProvider._dimensions(width, height)
        if seed is not None and (not isinstance(seed, int) or isinstance(seed, bool) or not 0 <= seed <= 2**32 - 1):
            raise ValueError("Image seed must be an unsigned 32-bit integer.")
        if heartbeat is not None and heartbeat() is False:
            raise RuntimeError("Image generation job lease was lost.")
        payload = {
            "model": self.model_id,
            "prompt": prompt.strip(),
            "size": f"{width}x{height}",
            "response_format": "b64_json",
        }
        if negative_prompt:
            payload["negative_prompt"] = negative_prompt
        if seed is not None:
            payload["seed"] = seed
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self.api_key:
            headers["Authorization"] = "Bearer " + self.api_key
        request = Request(
            self.base_url + "/v1/images/generations",
            data=json.dumps(payload, separators=(",", ":")).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with _open_local(request, timeout=self.timeout_seconds) as response:
                raw = response.read(_MAX_JSON_RESPONSE_BYTES + 1)
        except (HTTPError, URLError, TimeoutError, OSError) as exc:
            raise RuntimeError("LocalAI image generation request failed.") from exc
        if len(raw) > _MAX_JSON_RESPONSE_BYTES:
            raise RuntimeError("LocalAI returned an oversized image response.")
        try:
            result = json.loads(raw.decode("utf-8"))
            encoded = result["data"][0]["b64_json"]
            image_bytes = base64.b64decode(encoded, validate=True)
        except (UnicodeDecodeError, json.JSONDecodeError, KeyError, IndexError, TypeError, ValueError) as exc:
            raise RuntimeError("LocalAI returned an invalid base64 image response.") from exc
        if not image_bytes or len(image_bytes) > _MAX_IMAGE_RESPONSE_BYTES:
            raise RuntimeError("LocalAI image output is empty or exceeds the image size limit.")
        mime_type = ComfyUIImageProvider._image_type(image_bytes)
        if heartbeat is not None and heartbeat() is False:
            raise RuntimeError("Image generation job lease was lost.")
        return GeneratedImage(self.model_id, str(uuid.uuid4()), seed, mime_type, image_bytes)
