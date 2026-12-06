"""Telegram command handler that exposes MausBot to allowlisted owners."""
from __future__ import annotations

import json
import re
import threading
from pathlib import PurePosixPath
from typing import Any
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

from src.video.assets import MEDIA_TYPES
from src.agents.dispatch import is_executable_agent


_APPROVAL_SUMMARY = re.compile(r"^Execute task ([A-Za-z0-9_-]{1,128}) with agent ([A-Za-z0-9_-]{1,64})$")
_MAX_TELEGRAM_TEXT = 3900



def parse_actor_map(raw: str) -> dict[int, str]:
    """Parse TELEGRAM_ACTOR_MAP_JSON as Telegram numeric user IDs to actor IDs."""
    if not isinstance(raw, str):
        raise ValueError("Telegram actor map must be JSON text.")
    if not raw.strip():
        return {}
    try:
        value = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError("TELEGRAM_ACTOR_MAP_JSON must be valid JSON.") from exc
    if not isinstance(value, dict) or len(value) > 500:
        raise ValueError("TELEGRAM_ACTOR_MAP_JSON must be an object with at most 500 entries.")
    result = {}
    for key, actor_id in value.items():
        if not isinstance(key, str) or not key.isdigit() or not isinstance(actor_id, str) or not actor_id.strip() or len(actor_id) > 120:
            raise ValueError("Actor map keys must be Telegram numeric IDs and values must be actor IDs.")
        result[int(key)] = actor_id.strip()
    return result


class MausBotTelegramHandler:
    """Handle a small, explicit Telegram command surface for MausBot."""

    def __init__(
        self, coordinator, registry, task_store, agent_registry,
        job_queue, approval_store, owner_by_telegram_user: dict[int, str],
        *, bot_token: str | None = None, media_assets=None, perception_service=None,
        http_open=urlopen, max_media_bytes: int = 20_000_000,
        media_background: bool = False, max_concurrent_media_jobs: int = 2,
    ):
        if not isinstance(owner_by_telegram_user, dict) or not owner_by_telegram_user:
            raise ValueError("At least one Telegram-user to owner mapping is required.")
        for user_id, owner_id in owner_by_telegram_user.items():
            if not isinstance(user_id, int) or isinstance(user_id, bool) or user_id <= 0:
                raise ValueError("Telegram user IDs must be positive integers.")
            if not isinstance(owner_id, str) or not owner_id.strip() or len(owner_id) > 120:
                raise ValueError("Mapped owner IDs must be non-empty strings of at most 120 characters.")
        self.coordinator = coordinator
        self.registry = registry
        self.task_store = task_store
        self.agent_registry = agent_registry
        self.job_queue = job_queue
        self.approval_store = approval_store
        self.owner_by_telegram_user = dict(owner_by_telegram_user)
        if not isinstance(max_media_bytes, int) or isinstance(max_media_bytes, bool) or not 1_000_000 <= max_media_bytes <= 100_000_000:
            raise ValueError("max_media_bytes must be between 1 MB and 100 MB.")
        if bot_token is not None and (not isinstance(bot_token, str) or not bot_token.strip()):
            raise ValueError("bot_token must be a non-empty string when supplied.")
        if not callable(http_open):
            raise ValueError("http_open must be callable.")
        self.bot_token = bot_token
        self.media_assets = media_assets
        self.perception_service = perception_service
        self.http_open = http_open
        if not isinstance(media_background, bool):
            raise ValueError("media_background must be a boolean.")
        if not isinstance(max_concurrent_media_jobs, int) or isinstance(max_concurrent_media_jobs, bool) or not 1 <= max_concurrent_media_jobs <= 8:
            raise ValueError("max_concurrent_media_jobs must be between 1 and 8.")
        self.max_media_bytes = max_media_bytes
        self.media_background = media_background
        self._media_slots = threading.BoundedSemaphore(max_concurrent_media_jobs)

    @staticmethod
    def _reply(chat_id: int, text: str) -> dict[str, Any]:
        text = text.strip() or "No response."
        if len(text) > _MAX_TELEGRAM_TEXT:
            text = text[:_MAX_TELEGRAM_TEXT - 20] + "\n[response truncated]"
        return {"chat_id": chat_id, "text": text}

    def _dispatch(self, owner_id: str, prompt: str, capabilities: list[str], requested_agent: str | None = None) -> str:
        if not prompt.strip() or len(prompt) > 4000:
            return "Task text must contain 1 to 4000 characters."
        try:
            plan = self.coordinator.plan(
                prompt, capabilities, owner_id=owner_id, requested_agent=requested_agent,
                data_classification="internal", risk="write",
            )
        except LookupError:
            return "No compatible MausBot agent is configured for this task."
        except ValueError as exc:
            return str(exc)
        agent_id = plan["agent"]["id"]
        agent = next((
            row for row in self.agent_registry.list_agents(owner_id=owner_id)
            if row.get("id") == agent_id
        ), None)
        if not is_executable_agent(agent):
            return f"{agent_id} is listed but does not yet have an executable worker adapter."
        if agent.get("state") not in {"configured", "online"}:
            return f"{agent_id} is not ready. Its dedicated worker must be configured first."
        if not plan.get("approval_required"):
            return "This agent is missing its required approval policy; dispatch was refused."
        title = prompt.strip().splitlines()[0][:160]
        task = self.task_store.create_task(title, prompt.strip(), owner_id=owner_id)
        assigned = self.task_store.assign_agent(task["id"], agent_id, owner_id=owner_id)
        if assigned is None:
            self.task_store.update_status(task["id"], "failed", owner_id=owner_id)
            return "MausBot created the task but could not assign it. No job was queued."
        summary = f"Execute task {task['id']} with agent {agent_id}"
        approval = self.approval_store.create(
            "execute_task", summary, owner_id, owner_id=owner_id,
            metadata={"mausbot_plan_id": plan["plan_id"], "agent_id": agent_id, "task_id": task["id"]},
        )
        return (
            f"Task created: {task['id']}\nAgent: {agent_id}\n"
            f"Approval required: {approval['id']}\n"
            f"After reviewing the task, send /approve {approval['id']} then "
            f"/enqueue {task['id']} {approval['id']}."
        )

    def _approve(self, owner_id: str, approval_id: str) -> str:
        try:
            approval = self.approval_store.decide(
                approval_id, "approved", owner_id, owner_id=owner_id,
            )
        except ValueError as exc:
            return str(exc)
        if approval is None:
            return "Approval request was not found for your account."
        return f"Approved: {approval_id}. Use /enqueue <task_id> {approval_id} to queue the task."

    def _enqueue(self, owner_id: str, task_id: str, approval_id: str) -> str:
        approval = self.approval_store.get(approval_id, owner_id=owner_id)
        if not approval or approval.get("status") != "approved" or approval.get("action") != "execute_task":
            return "A matching approved task request is required before enqueue."
        match = _APPROVAL_SUMMARY.fullmatch(approval.get("summary", ""))
        if not match or match.group(1) != task_id:
            return "Approval does not match this task."
        agent_id = match.group(2)
        task = self.task_store.get_task(task_id, owner_id=owner_id)
        if not task or task.get("assigned_agent_id") != agent_id:
            return "Task not found or agent assignment does not match the approval."
        agent = next((
            row for row in self.agent_registry.list_agents(owner_id=owner_id)
            if row.get("id") == agent_id
        ), None)
        if not is_executable_agent(agent) or agent.get("state") not in {"configured", "online"}:
            return f"{agent_id} worker is not ready."
        existing = self.job_queue.list_jobs(status="queued", limit=500, owner_id=owner_id)
        existing += self.job_queue.list_jobs(status="running", limit=500, owner_id=owner_id)
        if any(job.get("task_id") == task_id or job.get("payload", {}).get("approval_id") == approval_id for job in existing):
            return f"Task {task_id} is already queued or running."
        payload = {
            "task_id": task_id, "approval_id": approval_id,
            "title": task.get("title", ""), "prompt": task.get("description", ""),
        }
        metadata = approval.get("metadata", {})
        plan_id = metadata.get("mausbot_plan_id") if isinstance(metadata, dict) else None
        if plan_id is not None:
            if not isinstance(plan_id, str):
                return "The linked MausBot plan is invalid; request a new task."
            payload["mausbot_plan_id"] = plan_id
        try:
            job = self.job_queue.enqueue(task_id, agent_id, payload, owner_id=owner_id)
        except ValueError as exc:
            return f"Could not enqueue task: {exc}"
        return f"Queued task {task_id} for {agent_id}. Job ID: {job['id']}."

    def _status(self, owner_id: str, task_id: str) -> str:
        task = self.task_store.get_task(task_id, owner_id=owner_id)
        if not task:
            return "Task not found."
        return (
            f"Task: {task['id']}\nTitle: {task.get('title', '')}\n"
            f"Status: {task.get('status', 'unknown')}\n"
            f"Agent: {task.get('assigned_agent_id') or 'unassigned'}"
        )

    @staticmethod
    def _media_message(message: dict[str, Any]):
        candidates = [
            ("photo", "image/jpeg", "Describe this image."),
            ("animation", "image/gif", "Describe this animation."),
            ("voice", "audio/ogg", "Transcribe this audio and summarize its content."),
            ("video", "video/mp4", "Summarize the events and audio in this video."),
            ("video_note", "video/mp4", "Summarize this video."),
        ]
        for key, mime_type, default_prompt in candidates:
            value = message.get(key)
            if value:
                if key == "photo":
                    value = value[-1] if isinstance(value, list) and value else None
                if isinstance(value, dict):
                    return value, mime_type, default_prompt
        audio = message.get("audio")
        if isinstance(audio, dict):
            return audio, audio.get("mime_type"), "Transcribe this audio and summarize its content."
        document = message.get("document")
        if isinstance(document, dict):
            return document, document.get("mime_type"), "Analyze this uploaded media file."
        return None

    def _download_telegram_media(self, file_id: str, mime_type: str, filename: str, owner_id: str):
        if not self.bot_token or self.media_assets is None:
            raise RuntimeError("Telegram media storage is not configured.")
        if mime_type not in MEDIA_TYPES:
            raise ValueError("Unsupported media type.")
        if not isinstance(file_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,1024}={0,2}", file_id):
            raise ValueError("Telegram media file ID is invalid.")
        info_url = "https://api.telegram.org/bot" + self.bot_token + "/getFile?" + urlencode({"file_id": file_id})
        with self.http_open(Request(info_url, headers={"Accept": "application/json"}), timeout=20) as response:
            raw_info = response.read(1_000_000)
        try:
            envelope = json.loads(raw_info.decode("utf-8"))
            result = envelope.get("result", {}) if envelope.get("ok") is True else {}
            file_path = result.get("file_path")
            file_size = result.get("file_size")
        except (UnicodeDecodeError, json.JSONDecodeError, AttributeError):
            raise RuntimeError("Telegram did not return valid media metadata.") from None
        if not isinstance(file_path, str) or len(file_path) > 1024:
            raise RuntimeError("Telegram media path is unavailable.")
        parsed_path = PurePosixPath(file_path)
        if parsed_path.is_absolute() or ".." in parsed_path.parts or not re.fullmatch(r"[A-Za-z0-9_./-]+", file_path):
            raise RuntimeError("Telegram returned an unsafe media path.")
        if file_size is not None and (
            not isinstance(file_size, int) or isinstance(file_size, bool)
            or file_size <= 0 or file_size > self.max_media_bytes
        ):
            raise ValueError("Telegram media exceeds the configured upload limit.")
        download_url = "https://api.telegram.org/file/bot" + self.bot_token + "/" + quote(file_path, safe="/")
        with self.http_open(Request(download_url, headers={"Accept": "application/octet-stream"}), timeout=60) as response:
            length_header = response.headers.get("Content-Length") if getattr(response, "headers", None) else None
            content_length = int(length_header) if length_header else file_size
            if content_length is not None and content_length > self.max_media_bytes:
                raise ValueError("Telegram media exceeds the configured upload limit.")
            return self.media_assets.save_stream(
                owner_id, filename, mime_type, response,
                content_length=content_length, max_bytes=self.max_media_bytes,
            )

    def _send_telegram_message(self, chat_id: int, text: str) -> None:
        if not self.bot_token:
            return
        body = json.dumps({"chat_id": chat_id, "text": text[:_MAX_TELEGRAM_TEXT]}).encode("utf-8")
        request = Request(
            "https://api.telegram.org/bot" + self.bot_token + "/sendMessage",
            data=body, headers={"Content-Type": "application/json"},
        )
        with self.http_open(request, timeout=20) as response:
            result = json.loads(response.read(1_000_000).decode("utf-8"))
        if not isinstance(result, dict) or result.get("ok") is not True:
            raise RuntimeError("Telegram rejected the follow-up message.")

    def _run_media_background(self, owner_id: str, chat_id: int, message: dict[str, Any]) -> None:
        try:
            self._send_telegram_message(chat_id, "Media received. Analysis is starting.")
            result = self._analyze_telegram_media(owner_id, message)
            self._send_telegram_message(chat_id, result)
        except Exception:
            try:
                self._send_telegram_message(chat_id, "Media analysis failed unexpectedly. Please retry.")
            except Exception:
                pass
        finally:
            self._media_slots.release()

    def _analyze_telegram_media(self, owner_id: str, message: dict[str, Any]) -> str:
        if self.perception_service is None or self.media_assets is None or not self.bot_token:
            return "Multimodal analysis is not configured on this Telegram worker."
        selected = self._media_message(message)
        if selected is None:
            return "Unsupported Telegram media type."
        media, mime_type, default_prompt = selected
        if mime_type not in MEDIA_TYPES:
            return "Unsupported media format. Send a supported image, audio or video file."
        file_id = media.get("file_id")
        file_size = media.get("file_size")
        if file_size is not None and (
            not isinstance(file_size, int) or isinstance(file_size, bool)
            or file_size <= 0 or file_size > self.max_media_bytes
        ):
            return "Media exceeds the configured Telegram upload limit."
        file_name = media.get("file_name")
        if not isinstance(file_name, str) or not file_name:
            file_name = "telegram-media" + MEDIA_TYPES[mime_type]
        else:
            file_name = PurePosixPath(file_name.replace("\\", "/")).name
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._ -]{0,119}", file_name):
                file_name = "telegram-media" + MEDIA_TYPES[mime_type]
        caption = message.get("caption")
        prompt = caption.strip()[:8000] if isinstance(caption, str) and caption.strip() else default_prompt
        try:
            asset = self._download_telegram_media(file_id, mime_type, file_name, owner_id)
            if mime_type.startswith("image/"):
                result = self.perception_service.analyze_image(owner_id, asset["id"], prompt, allow_remote=False)
            elif mime_type.startswith("audio/"):
                result = self.perception_service.analyze_audio(owner_id, asset["id"], prompt, transcribe=True, allow_remote=False)
            elif mime_type.startswith("video/"):
                result = self.perception_service.analyze_video(owner_id, asset["id"], prompt, allow_remote=False)
            else:
                return "Unsupported media format."
        except LookupError:
            return "No enabled local model supports this media type. Enable the local vision, ASR or Omni provider."
        except (RuntimeError, ValueError, OSError) as exc:
            return f"Media analysis failed: {exc}"
        response = f"Media analyzed with {result.provider_id} / {result.model_id}. Asset ID: {asset['id']}\n\n{result.text}"
        if result.transcript and result.transcript not in result.text:
            response += "\n\nTranscript:\n" + result.transcript
        if result.warnings:
            response += "\n\nWarnings: " + "; ".join(result.warnings)
        return response

    def handle_update(self, update: dict[str, Any]):
        message = update.get("message") if isinstance(update, dict) else None
        if not isinstance(message, dict):
            return None
        sender, chat = message.get("from"), message.get("chat")
        if not isinstance(sender, dict) or not isinstance(chat, dict):
            return None
        user_id, chat_id = sender.get("id"), chat.get("id")
        if chat.get("type") != "private":
            return None
        if not isinstance(user_id, int) or isinstance(user_id, bool) or user_id <= 0 or not isinstance(chat_id, int) or isinstance(chat_id, bool) or chat_id <= 0:
            return None
        owner_id = self.owner_by_telegram_user.get(user_id)
        if owner_id is None:
            return None
        if self._media_message(message) is not None:
            if self.media_background:
                if not self._media_slots.acquire(blocking=False):
                    return self._reply(chat_id, "Media analysis is busy. Please try again shortly.")
                thread = threading.Thread(
                    target=self._run_media_background, args=(owner_id, chat_id, dict(message)),
                    name="mausbot-telegram-media", daemon=True,
                )
                thread.start()
                return None
            return self._reply(chat_id, self._analyze_telegram_media(owner_id, message))
        text = message.get("text")
        if not isinstance(text, str) or not text.strip():
            return None

        raw = text.strip()
        command, _, argument = raw.partition(" ")
        command = command.split("@", 1)[0].lower()
        argument = argument.strip()
        if command in {"/start", "/help"}:
            reply = (
                "MausBot commands:\n"
                "/chat <text> — chat with a registered local model\n"
                "/task <text> — delegate a general task\n"
                "/delegate <agent_id> <text> — delegate to a configured agent\n"
                "/code <text> — delegate a coding task to Aider\n"
                "/opencode <text> — delegate a coding task to OpenCode\n"
                "/openclaw <text> — delegate a general task to OpenClaw\n"
                "/openhands <text> — delegate a coding task to OpenHands\n"
                "/agents — list configured agents\n"
                "/models — list registered models\n"
                "/approvals — list your pending approvals\n"
                "/approve <approval_id> — approve your pending task\n"
                "/reject <approval_id> — reject your pending task\n"
                "/enqueue <task_id> <approval_id> — queue an approved task\n"
                "/status <task_id> — check your task"
            )
        elif command == "/agents":
            rows = self.registry.list_agents(owner_id=owner_id)
            reply = "\n".join(
                f"{row['id']} — {row.get('state', 'planned')} — {', '.join(row.get('capabilities', []))}"
                for row in rows
            ) or "No agents are registered."
        elif command == "/models":
            rows = self.registry.list_models(owner_id=owner_id)
            reply = "\n".join(
                f"{row['id']} — {row.get('provider')} / {row.get('model_name')} — {row.get('data_policy')}"
                for row in rows
            ) or "No models are registered."
        elif command == "/chat":
            if not argument:
                reply = "Usage: /chat <your message>"
            else:
                try:
                    result = self.coordinator.complete_with_model(
                        [{"role": "user", "content": argument}],
                        ["general"], owner_id=owner_id, data_classification="internal",
                    )
                    reply = result["text"]
                except LookupError:
                    reply = "No compatible local chat model is configured."
                except (RuntimeError, ValueError) as exc:
                    reply = f"Model request failed: {exc}"
        elif command == "/task":
            reply = self._dispatch(owner_id, argument, ["general"])
        elif command == "/delegate":
            parts = argument.split(maxsplit=1)
            if len(parts) != 2:
                reply = "Usage: /delegate <agent_id> <task>"
            else:
                target_id, task_text = parts
                target = next((row for row in self.registry.list_agents(owner_id=owner_id) if row.get("id") == target_id), None)
                if target is None:
                    reply = "That agent is not registered for your account."
                else:
                    capabilities = target.get("capabilities") or ["general"]
                    reply = self._dispatch(owner_id, task_text, capabilities, requested_agent=target_id)
        elif command == "/code":
            reply = self._dispatch(owner_id, argument, ["coding"], requested_agent="aider")
        elif command == "/opencode":
            reply = self._dispatch(owner_id, argument, ["coding"], requested_agent="opencode")
        elif command == "/openclaw":
            reply = self._dispatch(owner_id, argument, ["general"], requested_agent="openclaw")
        elif command == "/openhands":
            reply = self._dispatch(owner_id, argument, ["coding"], requested_agent="openhands")
        elif command == "/approvals":
            rows = self.approval_store.list_pending(owner_id=owner_id)
            reply = "\n".join(f"{row['id']} — {row.get('summary', '')}" for row in rows) or "No pending approvals."
        elif command == "/approve":
            reply = self._approve(owner_id, argument) if argument else "Usage: /approve <approval_id>"
        elif command == "/reject":
            try:
                decision = self.approval_store.decide(argument, "rejected", owner_id, owner_id=owner_id) if argument else None
                reply = f"Rejected: {argument}" if decision else "Usage: /reject <approval_id>"
            except ValueError as exc:
                reply = str(exc)
        elif command == "/enqueue":
            parts = argument.split()
            reply = self._enqueue(owner_id, parts[0], parts[1]) if len(parts) == 2 else "Usage: /enqueue <task_id> <approval_id>"
        elif command == "/status":
            reply = self._status(owner_id, argument) if argument else "Usage: /status <task_id>"
        else:
            reply = "Unknown command. Send /help to see available commands."
        return self._reply(chat_id, reply)
