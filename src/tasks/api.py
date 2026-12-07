"""Authenticated WSGI API for workspace metadata; it never executes tasks."""
from __future__ import annotations

import hmac
import json
import os
import re
from urllib.parse import quote, unquote
from typing import Callable

from src.agents.registry import AgentRegistry
from src.agents.dispatch import is_executable_agent
from src.approvals.store import ApprovalStore
from src.jobs.sqlite_queue import SQLiteJobQueue
from src.jobs.supervisor import WorkerSupervisor
from src.auth.identity import TokenAuthenticator
from src.video.outputs import RenderOutputStore
from src.video.projects import VideoProjectStore
from src.video.assets import MediaAssetStore
from src.multimodal.voice_library import VoiceLibraryStore
from src.multimodal.pipeline import PerceptionService
from src.multimodal.image_generation import enqueue_storyboard_image_generation
from src.video.render_queue import enqueue_video_render
from .store import TaskStore

MAX_BODY_BYTES = 16_384
MAX_VOICE_UPLOAD_BODY_BYTES = 7_000_000
TASK_ID_RE = re.compile(r"^[0-9a-f-]{36}$")
APPROVAL_ID_RE = TASK_ID_RE


def create_app(
    store: TaskStore,
    api_token: str,
    approval_store: ApprovalStore | None = None,
    agent_registry: AgentRegistry | None = None,
    authenticated_actor: str = "api-user",
    job_queue: SQLiteJobQueue | None = None,
    worker_supervisor: WorkerSupervisor | None = None,
    token_authenticator: TokenAuthenticator | None = None,
    render_output_store: RenderOutputStore | None = None,
    voicebox_client=None,
    video_project_store: VideoProjectStore | None = None,
    media_asset_store: MediaAssetStore | None = None,
    voice_library_store: VoiceLibraryStore | None = None,
    media_asset_max_bytes: int | None = None,
    perception_service: PerceptionService | None = None,
) -> Callable:
    """Build a bearer-authenticated WSGI app.

    The bearer credential maps to a server-configured actor. The actor is never
    accepted from request JSON, preventing clients from self-asserting identity.
    """
    if not isinstance(api_token, str) or not api_token:
        raise ValueError("An API token is required.")
    if not isinstance(authenticated_actor, str) or not authenticated_actor.strip():
        raise ValueError("An authenticated actor identifier is required.")
    if perception_service is not None:
        if not isinstance(perception_service, PerceptionService):
            raise ValueError("perception_service must be a PerceptionService instance.")
        if media_asset_store is None or perception_service.assets is not media_asset_store:
            raise ValueError("PerceptionService must use the same injected MediaAssetStore.")
    if media_asset_max_bytes is None:
        try:
            configured_limit = int(os.environ.get("MEDIA_ASSET_MAX_BYTES", "0"))
        except ValueError as exc:
            raise ValueError("MEDIA_ASSET_MAX_BYTES must be a non-negative integer.") from exc
        if configured_limit < 0:
            raise ValueError("MEDIA_ASSET_MAX_BYTES must be a non-negative integer.")
        media_asset_max_bytes = configured_limit or None
    elif not isinstance(media_asset_max_bytes, int) or isinstance(media_asset_max_bytes, bool) or media_asset_max_bytes <= 0:
        raise ValueError("media_asset_max_bytes must be a positive integer or None.")

    def respond(start_response, status: str, payload: dict):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        start_response(status, [
            ("Content-Type", "application/json; charset=utf-8"),
            ("Content-Length", str(len(body))),
            ("Cache-Control", "no-store"),
        ])
        return [body]

    def read_payload(environ, max_bytes: int = MAX_BODY_BYTES):
        try:
            length = int(environ.get("CONTENT_LENGTH") or "0")
        except ValueError:
            return None, ("400 Bad Request", "invalid_content_length")
        if length < 0:
            return None, ("400 Bad Request", "invalid_content_length")
        if length > max_bytes:
            return None, ("413 Payload Too Large", "body_too_large")
        try:
            raw = environ["wsgi.input"].read(length)
            payload = json.loads(raw.decode("utf-8"))
        except (KeyError, UnicodeDecodeError, json.JSONDecodeError):
            return None, ("400 Bad Request", "invalid_json")
        if not isinstance(payload, dict):
            return None, ("400 Bad Request", "invalid_payload")
        return payload, None

    def safe_voice_profile(row: dict) -> dict:
        return {
            "id": row["id"], "name": row["name"], "selection_value": row["id"],
            "language": row.get("language", ""), "voice_type": "MOSS-TTS voice clone",
            "source": "moss", "created_at": row.get("created_at"),
            "updated_at": row.get("updated_at"),
        }

    def media_reference_error(actor_id: str, scenes) -> str | None:
        if not isinstance(scenes, list):
            return None
        references = []
        for scene in scenes:
            if isinstance(scene, dict):
                asset_ids = scene.get("asset_ids", [])
                if isinstance(asset_ids, list):
                    references.extend(asset_ids)
        if not references:
            return None
        if media_asset_store is None:
            return "media_assets_unavailable"
        try:
            if any(media_asset_store.get_metadata(actor_id, asset_id) is None for asset_id in references):
                return "media_asset_not_found_or_not_owned"
        except (OSError, RuntimeError, ValueError):
            return "media_assets_unavailable"
        return None

    def app(environ, start_response):
        method = environ.get("REQUEST_METHOD", "GET").upper()
        path = environ.get("PATH_INFO", "/")
        supplied = environ.get("HTTP_AUTHORIZATION", "")
        actor = token_authenticator.authenticate(supplied) if token_authenticator else None
        if token_authenticator is not None:
            if actor is None:
                return respond(start_response, "401 Unauthorized", {"ok": False, "error": "unauthorized"})
        elif not hmac.compare_digest(supplied, "Bearer " + api_token):
            return respond(start_response, "401 Unauthorized", {"ok": False, "error": "unauthorized"})
        actor_id = actor.actor_id if actor is not None else authenticated_actor.strip()

        analysis_match = re.fullmatch(r"/media/assets/([0-9a-f-]{36})/analyze", path)
        if method == "POST" and analysis_match:
            if media_asset_store is None or perception_service is None:
                return respond(start_response, "503 Service Unavailable", {"ok": False, "error": "perception_service_unavailable"})
            asset_id = analysis_match.group(1)
            if not TASK_ID_RE.fullmatch(asset_id):
                return respond(start_response, "404 Not Found", {"ok": False, "error": "media_asset_not_found_or_not_owned"})
            try:
                metadata = media_asset_store.get_metadata(actor_id, asset_id)
            except (OSError, RuntimeError, ValueError):
                return respond(start_response, "500 Internal Server Error", {"ok": False, "error": "media_assets_unavailable"})
            if metadata is None:
                return respond(start_response, "404 Not Found", {"ok": False, "error": "media_asset_not_found_or_not_owned"})
            payload, error = read_payload(environ)
            if error:
                return respond(start_response, error[0], {"ok": False, "error": error[1]})
            prompt = payload.get("prompt")
            mode = payload.get("mode", "auto")
            if not isinstance(mode, str) or mode not in {"auto", "transcribe", "understand"}:
                return respond(start_response, "400 Bad Request", {"ok": False, "error": "invalid_analysis_mode"})
            if prompt is not None and (
                not isinstance(prompt, str) or len(prompt) > 4000
            ):
                return respond(start_response, "400 Bad Request", {"ok": False, "error": "invalid_analysis_prompt"})
            mime_type = metadata["mime_type"]
            if mime_type.startswith("image/"):
                if mode != "auto":
                    return respond(start_response, "400 Bad Request", {"ok": False, "error": "analysis_mode_not_applicable"})
                selected_prompt = prompt or "Describe this image accurately."
                analyze = lambda: perception_service.analyze_image(actor_id, asset_id, selected_prompt)
            elif mime_type.startswith("audio/"):
                transcribe = mode != "understand"
                selected_prompt = prompt or (
                    "Transcribe the speech accurately." if transcribe
                    else "Describe the sounds and non-speech audio events."
                )
                analyze = lambda: perception_service.analyze_audio(
                    actor_id, asset_id, selected_prompt, transcribe=transcribe,
                )
            elif mime_type.startswith("video/"):
                if mode != "auto":
                    return respond(start_response, "400 Bad Request", {"ok": False, "error": "analysis_mode_not_applicable"})
                selected_prompt = prompt or "Summarize the video, its events and sounds."
                analyze = lambda: perception_service.analyze_video(actor_id, asset_id, selected_prompt)
            else:
                return respond(start_response, "415 Unsupported Media Type", {"ok": False, "error": "unsupported_media_type"})
            try:
                result = analyze()
            except LookupError:
                return respond(start_response, "404 Not Found", {"ok": False, "error": "media_asset_not_found_or_not_owned"})
            except ValueError as exc:
                return respond(start_response, "400 Bad Request", {"ok": False, "error": "invalid_media_analysis", "detail": str(exc)})
            except RuntimeError as exc:
                return respond(start_response, "503 Service Unavailable", {"ok": False, "error": "local_model_unavailable", "detail": str(exc)})
            return respond(start_response, "200 OK", {
                "ok": True, "asset_id": asset_id,
                "provider_id": result.provider_id, "model_id": result.model_id,
                "analysis": result.text, "transcript": result.transcript,
                "warnings": list(result.warnings),
            })

        media_preview_match = re.fullmatch(r"/media/assets/([0-9a-f-]{36})/preview", path)
        if method == "GET" and media_preview_match:
            if media_asset_store is None:
                return respond(start_response, "503 Service Unavailable", {"ok": False, "error": "media_assets_unavailable"})
            asset_id = media_preview_match.group(1)
            try:
                metadata = media_asset_store.get_metadata(actor_id, asset_id)
            except (OSError, RuntimeError, ValueError):
                return respond(start_response, "500 Internal Server Error", {"ok": False, "error": "media_assets_unavailable"})
            if metadata is None:
                return respond(start_response, "404 Not Found", {"ok": False, "error": "not_found"})
            if not metadata.get("mime_type", "").startswith("image/"):
                return respond(start_response, "415 Unsupported Media Type", {"ok": False, "error": "image_preview_only"})
            if metadata.get("size_bytes", 0) > 5_000_000:
                return respond(start_response, "413 Payload Too Large", {"ok": False, "error": "image_preview_too_large"})
            try:
                found = media_asset_store.read_bytes(actor_id, asset_id)
            except (OSError, RuntimeError, ValueError):
                return respond(start_response, "500 Internal Server Error", {"ok": False, "error": "media_assets_unavailable"})
            if found is None:
                return respond(start_response, "404 Not Found", {"ok": False, "error": "not_found"})
            record, raw = found
            headers = [
                ("Content-Type", record["mime_type"]),
                ("Content-Length", str(len(raw))),
                ("Content-Disposition", "inline; filename*=UTF-8''" + quote(record["filename"])),
                ("Cache-Control", "private, no-store"),
                ("X-Content-Type-Options", "nosniff"),
                ("Content-Security-Policy", "default-src 'none'; sandbox"),
            ]
            start_response("200 OK", headers)
            return [raw]

        if method == "GET" and path == "/media/assets":
            if media_asset_store is None:
                return respond(start_response, "503 Service Unavailable", {"ok": False, "error": "media_assets_unavailable"})
            try:
                assets = media_asset_store.list_assets(actor_id, limit=200)
            except (OSError, RuntimeError, ValueError):
                return respond(start_response, "500 Internal Server Error", {"ok": False, "error": "media_assets_unavailable"})
            safe_assets = [{key: row.get(key) for key in (
                "id", "filename", "mime_type", "size_bytes", "sha256", "created_at"
            )} for row in assets]
            return respond(start_response, "200 OK", {"ok": True, "assets": safe_assets})

        if method == "POST" and path == "/media/assets":
            if media_asset_store is None:
                return respond(start_response, "503 Service Unavailable", {"ok": False, "error": "media_assets_unavailable"})
            try:
                content_length = int(environ.get("CONTENT_LENGTH") or "0")
            except ValueError:
                return respond(start_response, "400 Bad Request", {"ok": False, "error": "invalid_content_length"})
            if content_length <= 0:
                return respond(start_response, "400 Bad Request", {"ok": False, "error": "invalid_content_length"})
            if media_asset_max_bytes is not None and content_length > media_asset_max_bytes:
                return respond(start_response, "413 Payload Too Large", {"ok": False, "error": "media_upload_too_large"})
            filename = unquote(environ.get("HTTP_X_FILENAME", ""))
            mime_type = environ.get("CONTENT_TYPE", "").split(";", 1)[0].strip().lower()
            stream = environ.get("wsgi.input")
            try:
                record = media_asset_store.save_stream(
                    actor_id, filename, mime_type, stream,
                    content_length=content_length, max_bytes=media_asset_max_bytes,
                )
            except ValueError as exc:
                message = str(exc)
                status = "413 Payload Too Large" if "deployment limit" in message else "400 Bad Request"
                error = "media_upload_too_large" if status.startswith("413") else "invalid_media_upload"
                return respond(start_response, status, {"ok": False, "error": error, "detail": message})
            except (OSError, RuntimeError):
                return respond(start_response, "500 Internal Server Error", {"ok": False, "error": "media_assets_unavailable"})
            return respond(start_response, "201 Created", {"ok": True, "asset": record})

        job_match = re.fullmatch(r"/jobs/([0-9a-f-]{36})", path)
        if method == "GET" and job_match:
            job_id = job_match.group(1)
            if not TASK_ID_RE.fullmatch(job_id):
                return respond(start_response, "404 Not Found", {"ok": False, "error": "not_found"})
            if job_queue is None:
                return respond(start_response, "503 Service Unavailable", {"ok": False, "error": "job_queue_unavailable"})
            try:
                job = job_queue.get(job_id, owner_id=actor_id)
            except (OSError, RuntimeError):
                return respond(start_response, "500 Internal Server Error", {"ok": False, "error": "job_queue_unavailable"})
            if job is None:
                return respond(start_response, "404 Not Found", {"ok": False, "error": "not_found"})
            return respond(start_response, "200 OK", {"ok": True, "job": {
                "id": job["id"], "task_id": job["task_id"], "agent_id": job["agent_id"],
                "status": job["status"], "attempts": job["attempts"],
                "max_attempts": job["max_attempts"], "last_error": job["last_error"],
                "result": job.get("result"),
                "created_at": job["created_at"], "updated_at": job["updated_at"]
            }})

        if method == "GET" and path == "/video/outputs":
            if render_output_store is None:
                return respond(start_response, "503 Service Unavailable", {"ok": False, "error": "video_outputs_unavailable"})
            try:
                outputs = render_output_store.list_outputs(actor_id)
            except (OSError, RuntimeError, ValueError):
                return respond(start_response, "500 Internal Server Error", {"ok": False, "error": "video_outputs_unavailable"})
            safe_outputs = [{key: row.get(key) for key in (
                "id", "project_id", "filename", "mime_type", "size_bytes", "created_at"
            )} for row in outputs]
            return respond(start_response, "200 OK", {"ok": True, "outputs": safe_outputs})

        video_preview_match = re.fullmatch(r"/video/outputs/([^/]+)/preview", path)
        if method == "GET" and video_preview_match:
            output_id = video_preview_match.group(1)
            if not TASK_ID_RE.fullmatch(output_id):
                return respond(start_response, "404 Not Found", {"ok": False, "error": "not_found"})
            if render_output_store is None:
                return respond(start_response, "503 Service Unavailable", {"ok": False, "error": "video_outputs_unavailable"})
            try:
                opened = render_output_store.open_download(actor_id, output_id)
            except (OSError, RuntimeError, ValueError):
                return respond(start_response, "500 Internal Server Error", {"ok": False, "error": "video_output_unavailable"})
            if opened is None:
                return respond(start_response, "404 Not Found", {"ok": False, "error": "not_found"})
            metadata, handle = opened
            size = metadata["size_bytes"]
            range_header = environ.get("HTTP_RANGE", "")
            start, end = 0, size - 1
            status = "200 OK"
            extra_headers = []
            if range_header:
                match = re.fullmatch(r"bytes=(\d*)-(\d*)", range_header.strip())
                if not match or "," in range_header or size <= 0:
                    handle.close()
                    body = b'{"ok":false,"error":"invalid_range"}'
                    start_response("416 Range Not Satisfiable", [
                        ("Content-Type", "application/json"),
                        ("Content-Length", str(len(body))),
                        ("Content-Range", f"bytes */{size}"),
                        ("Cache-Control", "private, no-store"),
                    ])
                    return [body]
                first, last = match.groups()
                if not first:
                    suffix = int(last or "0")
                    if suffix <= 0:
                        handle.close()
                        body = b'{"ok":false,"error":"invalid_range"}'
                        start_response("416 Range Not Satisfiable", [
                            ("Content-Type", "application/json"),
                            ("Content-Length", str(len(body))),
                            ("Content-Range", f"bytes */{size}"),
                            ("Cache-Control", "private, no-store"),
                        ])
                        return [body]
                    start = max(0, size - suffix)
                else:
                    start = int(first)
                    end = int(last) if last else size - 1
                if start >= size or end < start:
                    handle.close()
                    body = b'{"ok":false,"error":"range_not_satisfiable"}'
                    start_response("416 Range Not Satisfiable", [
                        ("Content-Type", "application/json"),
                        ("Content-Length", str(len(body))),
                        ("Content-Range", f"bytes */{size}"),
                        ("Cache-Control", "private, no-store"),
                    ])
                    return [body]
                end = min(end, size - 1)
                status = "206 Partial Content"
                extra_headers.append(("Content-Range", f"bytes {start}-{end}/{size}"))
            length = end - start + 1
            fallback = re.sub(r"[^A-Za-z0-9._-]", "_", metadata["filename"]).strip("._") or "video"
            disposition = "inline; filename=\"" + fallback + "\"; filename*=UTF-8''" + quote(metadata["filename"], safe="")
            headers = [
                ("Content-Type", metadata["mime_type"]),
                ("Content-Length", str(length)),
                ("Content-Disposition", disposition),
                ("Accept-Ranges", "bytes"),
                ("X-Content-Type-Options", "nosniff"),
                ("Cache-Control", "private, no-store"),
                ("Content-Security-Policy", "default-src 'none'; sandbox"),
                ("Vary", "Authorization, Cookie"),
            ] + extra_headers
            handle.seek(start)
            def stream_preview():
                remaining = length
                try:
                    while remaining > 0:
                        chunk = handle.read(min(256 * 1024, remaining))
                        if not chunk:
                            break
                        remaining -= len(chunk)
                        yield chunk
                finally:
                    handle.close()
            start_response(status, headers)
            return stream_preview()

        download_match = re.fullmatch(r"/video/outputs/([^/]+)/download", path)
        if method == "GET" and download_match:
            output_id = download_match.group(1)
            if not TASK_ID_RE.fullmatch(output_id):
                return respond(start_response, "404 Not Found", {"ok": False, "error": "not_found"})
            if render_output_store is None:
                return respond(start_response, "503 Service Unavailable", {"ok": False, "error": "video_outputs_unavailable"})
            try:
                opened = render_output_store.open_download(actor_id, output_id)
            except (OSError, RuntimeError, ValueError):
                return respond(start_response, "500 Internal Server Error", {"ok": False, "error": "video_output_unavailable"})
            if opened is None:
                return respond(start_response, "404 Not Found", {"ok": False, "error": "not_found"})
            metadata, handle = opened
            filename = metadata["filename"]
            fallback = re.sub(r"[^A-Za-z0-9._-]", "_", filename).strip("._") or "video"
            disposition = "attachment; filename=\"" + fallback + "\"; filename*=UTF-8''" + quote(filename, safe="")
            start_response("200 OK", [
                ("Content-Type", metadata["mime_type"]),
                ("Content-Length", str(metadata["size_bytes"])),
                ("Content-Disposition", disposition),
                ("X-Content-Type-Options", "nosniff"),
                ("Cache-Control", "private, no-store"),
            ])

            def stream_file():
                try:
                    while True:
                        chunk = handle.read(256 * 1024)
                        if not chunk:
                            break
                        yield chunk
                finally:
                    handle.close()

            return stream_file()


        if method == "GET" and path == "/video/projects":
            if video_project_store is None:
                return respond(start_response, "503 Service Unavailable", {"ok": False, "error": "video_projects_unavailable"})
            try:
                return respond(start_response, "200 OK", {"ok": True, "projects": video_project_store.list_projects(actor_id)})
            except (OSError, RuntimeError, ValueError):
                return respond(start_response, "500 Internal Server Error", {"ok": False, "error": "video_projects_unavailable"})

        if method == "POST" and path == "/video/projects":
            if video_project_store is None:
                return respond(start_response, "503 Service Unavailable", {"ok": False, "error": "video_projects_unavailable"})
            payload, error = read_payload(environ)
            if error:
                return respond(start_response, error[0], {"ok": False, "error": error[1]})
            media_error = media_reference_error(actor_id, payload.get("scenes"))
            if media_error:
                status = "503 Service Unavailable" if media_error == "media_assets_unavailable" else "404 Not Found"
                return respond(start_response, status, {"ok": False, "error": media_error})
            try:
                project = video_project_store.create(actor_id, payload.get("title"), payload.get("aspect_ratio"), payload.get("scenes"))
            except ValueError as exc:
                return respond(start_response, "400 Bad Request", {"ok": False, "error": str(exc)})
            except (OSError, RuntimeError):
                return respond(start_response, "500 Internal Server Error", {"ok": False, "error": "video_projects_unavailable"})
            return respond(start_response, "201 Created", {"ok": True, "project": project})


        image_generation_match = re.fullmatch(
            r"/video/projects/([0-9a-f-]{36})/scenes/([0-9]{1,3})/image", path
        )
        if method == "POST" and image_generation_match:
            project_id, scene_text = image_generation_match.groups()
            if not TASK_ID_RE.fullmatch(project_id):
                return respond(start_response, "404 Not Found", {"ok": False, "error": "not_found"})
            if os.environ.get("SAQLAIN_IMAGE_ENABLED", "0").strip().lower() not in {"1", "true", "yes", "on"}:
                return respond(start_response, "503 Service Unavailable", {"ok": False, "error": "image_generation_not_configured"})
            if video_project_store is None or job_queue is None:
                return respond(start_response, "503 Service Unavailable", {"ok": False, "error": "image_generation_queue_unavailable"})
            payload, error = read_payload(environ)
            if error:
                return respond(start_response, error[0], {"ok": False, "error": error[1]})
            try:
                job = enqueue_storyboard_image_generation(
                    job_queue, video_project_store, actor_id, project_id, int(scene_text),
                    prompt_override=payload.get("prompt_override"),
                    negative_prompt=payload.get("negative_prompt", ""),
                    seed=payload.get("seed"),
                )
            except LookupError:
                return respond(start_response, "404 Not Found", {"ok": False, "error": "not_found"})
            except IndexError:
                return respond(start_response, "404 Not Found", {"ok": False, "error": "scene_not_found"})
            except ValueError as exc:
                return respond(start_response, "400 Bad Request", {"ok": False, "error": str(exc)})
            except (OSError, RuntimeError):
                return respond(start_response, "500 Internal Server Error", {"ok": False, "error": "image_generation_enqueue_failed"})
            return respond(start_response, "202 Accepted", {"ok": True, "job": {
                "id": job["id"], "status": job["status"], "agent_id": job["agent_id"],
                "created_at": job["created_at"]
            }})

        render_match = re.fullmatch(r"/video/projects/([0-9a-f-]{36})/render", path)
        if method == "POST" and render_match:
            project_id = render_match.group(1)
            if not TASK_ID_RE.fullmatch(project_id):
                return respond(start_response, "404 Not Found", {"ok": False, "error": "not_found"})
            if video_project_store is None or job_queue is None:
                return respond(start_response, "503 Service Unavailable", {"ok": False, "error": "video_render_queue_unavailable"})
            project = video_project_store.get(actor_id, project_id)
            if project is None:
                return respond(start_response, "404 Not Found", {"ok": False, "error": "not_found"})
            payload, error = read_payload(environ)
            if error:
                return respond(start_response, error[0], {"ok": False, "error": error[1]})
            try:
                job = enqueue_video_render(job_queue, video_project_store, actor_id,
                                           project_id, payload.get("budget"))
            except LookupError:
                return respond(start_response, "404 Not Found", {"ok": False, "error": "not_found"})
            except ValueError as exc:
                return respond(start_response, "400 Bad Request", {"ok": False, "error": str(exc)})
            except (OSError, RuntimeError):
                return respond(start_response, "500 Internal Server Error", {"ok": False, "error": "video_render_enqueue_failed"})
            return respond(start_response, "202 Accepted", {"ok": True, "job": {
                "id": job["id"], "status": job["status"], "agent_id": job["agent_id"],
                "created_at": job["created_at"]
            }})

        video_project_match = re.fullmatch(r"/video/projects/([0-9a-f-]{36})", path)
        if video_project_match and method in {"GET", "PUT"}:
            if video_project_store is None:
                return respond(start_response, "503 Service Unavailable", {"ok": False, "error": "video_projects_unavailable"})
            project_id = video_project_match.group(1)
            if not TASK_ID_RE.fullmatch(project_id):
                return respond(start_response, "404 Not Found", {"ok": False, "error": "not_found"})
            if method == "GET":
                try:
                    project = video_project_store.get(actor_id, project_id)
                except (OSError, RuntimeError, ValueError):
                    return respond(start_response, "500 Internal Server Error", {"ok": False, "error": "video_projects_unavailable"})
                if project is None:
                    return respond(start_response, "404 Not Found", {"ok": False, "error": "not_found"})
                return respond(start_response, "200 OK", {"ok": True, "project": project})
            payload, error = read_payload(environ)
            if error:
                return respond(start_response, error[0], {"ok": False, "error": error[1]})
            media_error = media_reference_error(actor_id, payload.get("scenes"))
            if media_error:
                status = "503 Service Unavailable" if media_error == "media_assets_unavailable" else "404 Not Found"
                return respond(start_response, status, {"ok": False, "error": media_error})
            try:
                project = video_project_store.update(actor_id, project_id, payload.get("title"),
                                                      payload.get("aspect_ratio"), payload.get("scenes"))
            except ValueError as exc:
                return respond(start_response, "400 Bad Request", {"ok": False, "error": str(exc)})
            except (OSError, RuntimeError):
                return respond(start_response, "500 Internal Server Error", {"ok": False, "error": "video_projects_unavailable"})
            if project is None:
                return respond(start_response, "404 Not Found", {"ok": False, "error": "not_found"})
            return respond(start_response, "200 OK", {"ok": True, "project": project})

        if method == "GET" and path == "/video/voices/profiles":
            if voice_library_store is not None:
                try:
                    profiles = [safe_voice_profile(row) for row in voice_library_store.list_profiles(actor_id)]
                except (OSError, RuntimeError, ValueError):
                    return respond(start_response, "500 Internal Server Error", {"ok": False, "error": "voice_library_unavailable"})
                return respond(start_response, "200 OK", {"ok": True, "profiles": profiles})
            if voicebox_client is None:
                return respond(start_response, "503 Service Unavailable", {"ok": False, "error": "voicebox_unavailable"})
            try:
                profiles = voicebox_client.list_profiles()
            except (OSError, RuntimeError, ValueError):
                return respond(start_response, "502 Bad Gateway", {"ok": False, "error": "voicebox_discovery_failed"})
            return respond(start_response, "200 OK", {"ok": True, "profiles": profiles})

        if method == "POST" and path == "/video/voices/profiles":
            if voice_library_store is None or media_asset_store is None:
                return respond(start_response, "503 Service Unavailable", {"ok": False, "error": "voice_library_unavailable"})
            payload, error = read_payload(environ, max_bytes=MAX_VOICE_UPLOAD_BODY_BYTES)
            if error:
                return respond(start_response, error[0], {"ok": False, "error": error[1]})
            if not isinstance(payload.get("mime_type"), str):
                return respond(start_response, "400 Bad Request", {"ok": False, "error": "invalid_media_mime_type"})
            asset = None

            def cleanup_uploaded_asset() -> bool:
                if asset is None:
                    return True
                try:
                    return media_asset_store.delete(actor_id, asset["id"])
                except (OSError, RuntimeError, ValueError):
                    return False

            try:
                asset = media_asset_store.save_base64(
                    actor_id, payload.get("filename", "voice-reference.wav"),
                    payload.get("mime_type"), payload.get("content_base64"),
                )
                profile = voice_library_store.create(
                    actor_id, payload.get("name"), asset["id"],
                    payload.get("reference_transcript"),
                    language=payload.get("language") or None,
                    instructions=payload.get("instructions") or None,
                    voice=payload.get("voice", "default"),
                )
            except ValueError as exc:
                cleaned = cleanup_uploaded_asset()
                if not cleaned:
                    return respond(start_response, "500 Internal Server Error", {"ok": False, "error": "voice_asset_cleanup_failed"})
                return respond(start_response, "400 Bad Request", {"ok": False, "error": str(exc)})
            except LookupError:
                cleaned = cleanup_uploaded_asset()
                if not cleaned:
                    return respond(start_response, "500 Internal Server Error", {"ok": False, "error": "voice_asset_cleanup_failed"})
                return respond(start_response, "400 Bad Request", {"ok": False, "error": "voice_reference_not_found"})
            except (OSError, RuntimeError):
                cleaned = cleanup_uploaded_asset()
                if not cleaned:
                    return respond(start_response, "500 Internal Server Error", {"ok": False, "error": "voice_asset_cleanup_failed"})
                return respond(start_response, "500 Internal Server Error", {"ok": False, "error": "voice_library_unavailable"})
            return respond(start_response, "201 Created", {"ok": True, "profile": safe_voice_profile(profile)})

        voice_profile_match = re.fullmatch(r"/video/voices/profiles/([0-9a-f-]{36})", path)
        if method == "DELETE" and voice_profile_match:
            profile_id = voice_profile_match.group(1)
            if not TASK_ID_RE.fullmatch(profile_id):
                return respond(start_response, "404 Not Found", {"ok": False, "error": "not_found"})
            if voice_library_store is None or video_project_store is None:
                return respond(start_response, "503 Service Unavailable", {"ok": False, "error": "voice_library_unavailable"})
            try:
                profile = voice_library_store.get(actor_id, profile_id)
                if profile is None:
                    return respond(start_response, "404 Not Found", {"ok": False, "error": "not_found"})
                projects = video_project_store.list_projects(actor_id)
                if any(scene.get("voice_profile") == profile_id
                       for project in projects for scene in project.get("scenes", [])):
                    return respond(start_response, "409 Conflict", {"ok": False, "error": "voice_profile_in_use"})
                deleted = voice_library_store.delete(actor_id, profile_id)
            except (OSError, RuntimeError, ValueError):
                return respond(start_response, "500 Internal Server Error", {"ok": False, "error": "voice_library_unavailable"})
            return respond(start_response, "200 OK", {"ok": True, "deleted": deleted})

        preset_match = re.fullmatch(r"/video/voices/presets/([a-z0-9_]{1,50})", path)
        if method == "GET" and preset_match:
            if voicebox_client is None:
                return respond(start_response, "503 Service Unavailable", {"ok": False, "error": "voicebox_unavailable"})
            try:
                voices = voicebox_client.list_preset_voices(preset_match.group(1))
            except (OSError, RuntimeError, ValueError):
                return respond(start_response, "502 Bad Gateway", {"ok": False, "error": "voicebox_discovery_failed"})
            return respond(start_response, "200 OK", {"ok": True, "voices": voices})

        if method == "GET" and path == "/health":
            return respond(start_response, "200 OK", {"ok": True, "service": "workspace"})

        if method == "GET" and path == "/worker/health":
            if worker_supervisor is None:
                return respond(start_response, "503 Service Unavailable", {"ok": False, "error": "worker_monitoring_unavailable"})
            return respond(start_response, "200 OK", {"ok": True, "worker": worker_supervisor.health()})

        if method == "GET" and path == "/jobs/summary":
            if job_queue is None:
                return respond(start_response, "503 Service Unavailable", {"ok": False, "error": "job_queue_unavailable"})
            try:
                snapshot = job_queue.monitoring_snapshot(owner_id=actor_id)
            except (OSError, RuntimeError):
                return respond(start_response, "500 Internal Server Error", {"ok": False, "error": "job_queue_unavailable"})
            return respond(start_response, "200 OK", {"ok": True, "queue": snapshot})

        if method == "GET" and path == "/agents":
            if agent_registry is None:
                return respond(start_response, "503 Service Unavailable", {"ok": False, "error": "agent_registry_unavailable"})
            try:
                return respond(start_response, "200 OK", {"ok": True, "agents": agent_registry.list_agents(owner_id=actor_id)})
            except RuntimeError:
                return respond(start_response, "500 Internal Server Error", {"ok": False, "error": "agent_registry_unavailable"})

        if method == "POST" and path == "/agents":
            if agent_registry is None:
                return respond(start_response, "503 Service Unavailable", {"ok": False, "error": "agent_registry_unavailable"})
            payload, error = read_payload(environ)
            if error:
                return respond(start_response, error[0], {"ok": False, "error": error[1]})
            try:
                agent = agent_registry.register(payload.get("agent_id"), payload.get("name"),
                                                payload.get("role"), payload.get("protocol", "internal"),
                                                owner_id=actor_id)
            except ValueError as exc:
                return respond(start_response, "400 Bad Request", {"ok": False, "error": str(exc)})
            except RuntimeError:
                return respond(start_response, "500 Internal Server Error", {"ok": False, "error": "agent_registry_unavailable"})
            return respond(start_response, "201 Created", {"ok": True, "agent": agent})

        if method == "GET" and path == "/tasks":
            try:
                return respond(start_response, "200 OK", {"ok": True, "tasks": store.list_tasks(owner_id=actor_id)})
            except RuntimeError:
                return respond(start_response, "500 Internal Server Error", {"ok": False, "error": "task_store_unavailable"})

        if method == "POST" and path == "/tasks":
            payload, error = read_payload(environ)
            if error:
                return respond(start_response, error[0], {"ok": False, "error": error[1]})
            try:
                task = store.create_task(payload.get("title"), payload.get("description", ""), owner_id=actor_id)
            except ValueError as exc:
                return respond(start_response, "400 Bad Request", {"ok": False, "error": str(exc)})
            except RuntimeError:
                return respond(start_response, "500 Internal Server Error", {"ok": False, "error": "task_store_unavailable"})
            return respond(start_response, "201 Created", {"ok": True, "task": task})

        enqueue_match = re.fullmatch(r"/tasks/([^/]+)/enqueue", path)
        if method == "POST" and enqueue_match:
            task_id = enqueue_match.group(1)
            if not TASK_ID_RE.fullmatch(task_id):
                return respond(start_response, "404 Not Found", {"ok": False, "error": "not_found"})
            if job_queue is None or agent_registry is None:
                return respond(start_response, "503 Service Unavailable", {"ok": False, "error": "job_queue_unavailable"})
            try:
                task = store.get_task(task_id, owner_id=actor_id)
                if task is None:
                    return respond(start_response, "404 Not Found", {"ok": False, "error": "not_found"})
                if task.get("status") != "queued":
                    return respond(start_response, "409 Conflict", {"ok": False, "error": "task_not_queued"})
                agent_id = task.get("assigned_agent_id")
                agent = next((row for row in agent_registry.list_agents(owner_id=actor_id) if row.get("id") == agent_id), None)
                if agent is None:
                    return respond(start_response, "409 Conflict", {"ok": False, "error": "task_agent_not_registered"})
                if agent.get("state") not in {"configured", "online"}:
                    return respond(start_response, "409 Conflict", {"ok": False, "error": "task_agent_not_ready"})
                job_payload = {
                    "task_id": task["id"], "title": task["title"],
                    "description": task["description"], "agent_id": agent_id,
                }
                if is_executable_agent(agent):
                    if approval_store is None:
                        return respond(start_response, "503 Service Unavailable", {"ok": False, "error": "approval_store_unavailable"})
                    approval_payload, approval_error = read_payload(environ)
                    if approval_error:
                        return respond(start_response, approval_error[0], {"ok": False, "error": approval_error[1]})
                    approval_id = approval_payload.get("approval_id")
                    approval = approval_store.get(approval_id, owner_id=actor_id) if isinstance(approval_id, str) else None
                    expected_summary = f"Execute task {task['id']} with agent {agent_id}"
                    if approval is None or approval.get("status") != "approved" or approval.get("action") != "execute_task" or approval.get("summary") != expected_summary:
                        return respond(start_response, "409 Conflict", {"ok": False, "error": "agent_execution_approval_required"})
                    job_payload["approval_id"] = approval_id
                    metadata = approval.get("metadata", {})
                    if isinstance(metadata, dict) and "mausbot_plan_id" in metadata:
                        plan_id = metadata.get("mausbot_plan_id")
                        if (not isinstance(plan_id, str) or not TASK_ID_RE.fullmatch(plan_id)
                                or metadata.get("task_id") != task["id"]
                                or metadata.get("agent_id") != agent_id):
                            return respond(start_response, "409 Conflict", {
                                "ok": False, "error": "mausbot_plan_approval_mismatch",
                            })
                        job_payload["mausbot_plan_id"] = plan_id
                job = job_queue.enqueue(task["id"], agent_id, job_payload, owner_id=actor_id)
            except (RuntimeError, OSError):
                return respond(start_response, "500 Internal Server Error", {"ok": False, "error": "job_queue_unavailable"})
            except ValueError as exc:
                return respond(start_response, "400 Bad Request", {"ok": False, "error": str(exc)})
            return respond(start_response, "202 Accepted", {"ok": True, "job": job})

        if method == "POST" and path == "/approvals":
            if approval_store is None:
                return respond(start_response, "503 Service Unavailable", {"ok": False, "error": "approval_store_unavailable"})
            payload, error = read_payload(environ)
            if error:
                return respond(start_response, error[0], {"ok": False, "error": error[1]})
            try:
                record = approval_store.create(payload.get("action"), payload.get("summary"),
                                               actor_id, payload.get("ttl_minutes", 30),
                                               owner_id=actor_id)
            except ValueError as exc:
                return respond(start_response, "400 Bad Request", {"ok": False, "error": str(exc)})
            except RuntimeError:
                return respond(start_response, "500 Internal Server Error", {"ok": False, "error": "approval_store_unavailable"})
            return respond(start_response, "201 Created", {"ok": True, "approval": record})

        if method == "GET" and path == "/approvals/pending":
            if approval_store is None:
                return respond(start_response, "503 Service Unavailable", {"ok": False, "error": "approval_store_unavailable"})
            try:
                return respond(start_response, "200 OK", {"ok": True, "approvals": approval_store.list_pending(owner_id=actor_id)})
            except RuntimeError:
                return respond(start_response, "500 Internal Server Error", {"ok": False, "error": "approval_store_unavailable"})

        decision_match = re.fullmatch(r"/approvals/([^/]+)/decision", path)
        if method == "POST" and decision_match:
            approval_id = decision_match.group(1)
            if not APPROVAL_ID_RE.fullmatch(approval_id):
                return respond(start_response, "404 Not Found", {"ok": False, "error": "not_found"})
            if approval_store is None:
                return respond(start_response, "503 Service Unavailable", {"ok": False, "error": "approval_store_unavailable"})
            payload, error = read_payload(environ)
            if error:
                return respond(start_response, error[0], {"ok": False, "error": error[1]})
            pending = approval_store.get(approval_id, owner_id=actor_id)
            mausbot_task = None
            if (isinstance(pending, dict) and pending.get("action") == "execute_task"
                    and isinstance(pending.get("metadata"), dict)
                    and "mausbot_plan_id" in pending["metadata"]):
                metadata = pending["metadata"]
                task_id, agent_id, plan_id = (
                    metadata.get("task_id"), metadata.get("agent_id"), metadata.get("mausbot_plan_id")
                )
                if (not isinstance(task_id, str) or not TASK_ID_RE.fullmatch(task_id)
                        or not isinstance(agent_id, str) or not agent_id.strip()
                        or not isinstance(plan_id, str) or not TASK_ID_RE.fullmatch(plan_id)):
                    return respond(start_response, "409 Conflict", {"ok": False, "error": "mausbot_plan_approval_mismatch"})
                mausbot_task = store.get_task(task_id, owner_id=actor_id)
                if (mausbot_task is None or mausbot_task.get("assigned_agent_id") != agent_id
                        or mausbot_task.get("status") not in {"pending", "waiting_approval"}):
                    return respond(start_response, "409 Conflict", {"ok": False, "error": "mausbot_task_approval_mismatch"})
            try:
                record = approval_store.decide(approval_id, payload.get("decision"), actor_id, owner_id=actor_id)
            except ValueError as exc:
                return respond(start_response, "409 Conflict", {"ok": False, "error": str(exc)})
            except RuntimeError:
                return respond(start_response, "500 Internal Server Error", {"ok": False, "error": "approval_store_unavailable"})
            if record is None:
                return respond(start_response, "404 Not Found", {"ok": False, "error": "not_found"})
            if mausbot_task is not None:
                next_status = "queued" if record.get("status") == "approved" else "cancelled"
                updated_task = store.update_status(mausbot_task["id"], next_status, owner_id=actor_id)
                if updated_task is None:
                    return respond(start_response, "409 Conflict", {"ok": False, "error": "mausbot_task_status_update_failed"})
            return respond(start_response, "200 OK", {"ok": True, "approval": record})

        assignment_match = re.fullmatch(r"/tasks/([^/]+)/assignment", path)
        if method == "PATCH" and assignment_match:
            task_id = assignment_match.group(1)
            if not TASK_ID_RE.fullmatch(task_id):
                return respond(start_response, "404 Not Found", {"ok": False, "error": "not_found"})
            if agent_registry is None:
                return respond(start_response, "503 Service Unavailable", {"ok": False, "error": "agent_registry_unavailable"})
            payload, error = read_payload(environ)
            if error:
                return respond(start_response, error[0], {"ok": False, "error": error[1]})
            agent_id = payload.get("agent_id")
            try:
                agent = next((row for row in agent_registry.list_agents() if row.get("id") == agent_id), None)
                if agent is None:
                    return respond(start_response, "404 Not Found", {"ok": False, "error": "agent_not_found"})
                if agent.get("state") not in {"configured", "online"}:
                    return respond(start_response, "409 Conflict", {"ok": False, "error": "agent_not_ready"})
                task = store.assign_agent(task_id, agent_id, owner_id=actor_id)
            except ValueError as exc:
                return respond(start_response, "400 Bad Request", {"ok": False, "error": str(exc)})
            except RuntimeError:
                return respond(start_response, "500 Internal Server Error", {"ok": False, "error": "workspace_store_unavailable"})
            if task is None:
                return respond(start_response, "404 Not Found", {"ok": False, "error": "not_found"})
            return respond(start_response, "200 OK", {"ok": True, "task": task})

        match = re.fullmatch(r"/tasks/([^/]+)(?:/status)?", path)
        if match:
            task_id = match.group(1)
            if not TASK_ID_RE.fullmatch(task_id):
                return respond(start_response, "404 Not Found", {"ok": False, "error": "not_found"})
            if method == "GET" and not path.endswith("/status"):
                try:
                    task = store.get_task(task_id, owner_id=actor_id)
                except RuntimeError:
                    return respond(start_response, "500 Internal Server Error", {"ok": False, "error": "task_store_unavailable"})
                if task is None:
                    return respond(start_response, "404 Not Found", {"ok": False, "error": "not_found"})
                return respond(start_response, "200 OK", {"ok": True, "task": task})

            if method == "PATCH" and path.endswith("/status"):
                payload, error = read_payload(environ)
                if error:
                    return respond(start_response, error[0], {"ok": False, "error": error[1]})
                try:
                    task = store.update_status(task_id, payload.get("status"), owner_id=actor_id)
                except ValueError as exc:
                    return respond(start_response, "400 Bad Request", {"ok": False, "error": str(exc)})
                except RuntimeError:
                    return respond(start_response, "500 Internal Server Error", {"ok": False, "error": "task_store_unavailable"})
                if task is None:
                    return respond(start_response, "404 Not Found", {"ok": False, "error": "not_found"})
                return respond(start_response, "200 OK", {"ok": True, "task": task})

        return respond(start_response, "404 Not Found", {"ok": False, "error": "not_found"})

    return app
