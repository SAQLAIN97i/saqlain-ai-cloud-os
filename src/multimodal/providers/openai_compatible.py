"""Local OpenAI-compatible inference adapters for open-weight model servers.

These adapters only talk to loopback endpoints by default. They do not download
models or silently contact hosted inference providers. Deploy the model server
separately, then inject credentials/configuration from the host environment.
"""
from __future__ import annotations

import base64
import json
import mimetypes
import uuid
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, HTTPRedirectHandler, ProxyHandler, build_opener

from src.multimodal.models import Capability, PerceptionRequest, PerceptionResult


_MAX_RESPONSE_BYTES = 2_000_000
_MAX_VISION_REQUEST_BYTES = 20_000_000
_MAX_VISION_IMAGES = 16
_MAX_TIMEOUT_SECONDS = 1800
_LOCAL_HOSTS = {"127.0.0.1", "::1", "localai"}


def _local_base_url(value: str) -> str:
    if not isinstance(value, str) or len(value) > 500:
        raise ValueError("Inference base URL is invalid.")
    parsed = urlsplit(value)
    if parsed.scheme != "http" or parsed.hostname not in _LOCAL_HOSTS:
        raise ValueError("Local model adapters only allow literal loopback IP addresses or the trusted LocalAI service over HTTP.")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("Inference base URL must not contain credentials, query or fragment.")
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("Inference base URL has an invalid port.") from exc
    if port is not None and not 1 <= port <= 65535:
        raise ValueError("Inference base URL port is invalid.")
    return value.rstrip("/")


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _open_local(request: Request, *, timeout: int):
    """Open only the configured loopback endpoint; never follow redirects."""
    return build_opener(ProxyHandler({}), _NoRedirect).open(request, timeout=timeout)


def _validate_api_key(api_key: str | None) -> str | None:
    if api_key is not None and (not isinstance(api_key, str) or len(api_key) > 4096 or chr(13) in api_key or chr(10) in api_key):
        raise ValueError("Inference API key is invalid.")
    return api_key


def _post_json(url: str, payload: dict, timeout: int, api_key: str | None) -> dict:
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if api_key:
        headers["Authorization"] = "Bearer " + api_key
    body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    req = Request(url, data=body, headers=headers, method="POST")
    try:
        with _open_local(req, timeout=timeout) as response:
            raw = response.read(_MAX_RESPONSE_BYTES + 1)
    except (HTTPError, URLError, TimeoutError, OSError) as exc:
        raise RuntimeError("Local model inference request failed.") from exc
    if len(raw) > _MAX_RESPONSE_BYTES:
        raise RuntimeError("Local model returned an oversized response.")
    try:
        result = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RuntimeError("Local model returned invalid JSON.") from exc
    if not isinstance(result, dict):
        raise RuntimeError("Local model returned an invalid response shape.")
    return result


class OpenAICompatibleVisionProvider:
    """Vision-only adapter for local vLLM/llama.cpp/Ollama-compatible chat APIs."""

    def __init__(self, model_id: str, *, base_url: str = "http://127.0.0.1:8000/v1",
                 api_key: str | None = None, timeout_seconds: int = 120):
        if not isinstance(model_id, str) or not model_id.strip() or len(model_id) > 200:
            raise ValueError("A model identifier is required.")
        if not isinstance(timeout_seconds, int) or isinstance(timeout_seconds, bool) or not 1 <= timeout_seconds <= _MAX_TIMEOUT_SECONDS:
            raise ValueError("Timeout must be between 1 and 1800 seconds.")
        self.provider_id = "local-openai-compatible-vision"
        self.model_id = model_id.strip()
        self.capabilities = frozenset({Capability.VISION})
        self.base_url = _local_base_url(base_url)
        self.api_key = _validate_api_key(api_key)
        self.timeout_seconds = timeout_seconds

    def analyze(self, request: PerceptionRequest) -> PerceptionResult:
        if request.required_capabilities != frozenset({Capability.VISION}) or request.task_kind != "image":
            raise ValueError("This adapter only supports single-task image vision requests.")
        if len(request.media) > _MAX_VISION_IMAGES or sum(len(m.data) for m in request.media) > _MAX_VISION_REQUEST_BYTES:
            raise ValueError("Vision request exceeds the local adapter media budget.")
        content = [{"type": "text", "text": request.prompt or "Describe this image accurately."}]
        for media in request.media:
            if not media.mime_type.startswith("image/"):
                raise ValueError("Vision adapter received a non-image media part.")
            encoded = base64.b64encode(media.data).decode("ascii")
            content.append({"type": "image_url", "image_url": {
                "url": f"data:{media.mime_type};base64,{encoded}"
            }})
        payload = {"model": self.model_id, "messages": [{"role": "user", "content": content}],
                   "temperature": 0.2}
        result = _post_json(self.base_url + "/chat/completions", payload,
                            self.timeout_seconds, self.api_key)
        try:
            text = result["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise RuntimeError("Local vision model response is missing assistant content.") from exc
        if isinstance(text, list):
            text = "\n".join(str(item.get("text", "")) for item in text if isinstance(item, dict))
        if not isinstance(text, str) or len(text) > 100_000:
            raise RuntimeError("Local vision model returned invalid or oversized text.")
        return PerceptionResult(self.provider_id, self.model_id, text)


class OpenAICompatibleASRProvider:
    """Speech-to-text adapter for a local OpenAI-compatible /audio/transcriptions API."""

    def __init__(self, model_id: str, *, base_url: str = "http://127.0.0.1:8000/v1",
                 api_key: str | None = None, timeout_seconds: int = 180):
        if not isinstance(model_id, str) or not model_id.strip() or len(model_id) > 200:
            raise ValueError("A model identifier is required.")
        if not isinstance(timeout_seconds, int) or isinstance(timeout_seconds, bool) or not 1 <= timeout_seconds <= _MAX_TIMEOUT_SECONDS:
            raise ValueError("Timeout must be between 1 and 1800 seconds.")
        self.provider_id = "local-openai-compatible-asr"
        self.model_id = model_id.strip()
        self.capabilities = frozenset({Capability.SPEECH_TO_TEXT})
        self.base_url = _local_base_url(base_url)
        self.api_key = _validate_api_key(api_key)
        self.timeout_seconds = timeout_seconds

    def analyze(self, request: PerceptionRequest) -> PerceptionResult:
        if request.required_capabilities != frozenset({Capability.SPEECH_TO_TEXT}) or request.task_kind != "audio":
            raise ValueError("This adapter only supports speech-to-text audio requests.")
        if len(request.media) != 1:
            raise ValueError("ASR adapter expects exactly one audio file.")
        media = request.media[0]
        if not media.mime_type.startswith("audio/"):
            raise ValueError("ASR adapter received non-audio media.")
        if len(media.data) > 10_000_000:
            raise ValueError("ASR media exceeds the local adapter audio budget.")
        extension = mimetypes.guess_extension(media.mime_type) or ".audio"
        boundary = "saqlain-" + uuid.uuid4().hex
        fields = [
            ("model", self.model_id.encode()),
            ("response_format", b"json"),
            ("prompt", request.prompt.encode("utf-8")),
        ]
        chunks = []
        for key, value in fields:
            chunks.extend([f"--{boundary}\r\n".encode(),
                           f'Content-Disposition: form-data; name="{key}"\r\n\r\n'.encode(),
                           value, b"\r\n"])
        chunks.extend([f"--{boundary}\r\n".encode(),
                       f'Content-Disposition: form-data; name="file"; filename="audio{extension}"\r\n'.encode(),
                       f"Content-Type: {media.mime_type}\r\n\r\n".encode(),
                       media.data, b"\r\n", f"--{boundary}--\r\n".encode()])
        headers = {"Content-Type": f"multipart/form-data; boundary={boundary}", "Accept": "application/json"}
        if self.api_key:
            headers["Authorization"] = "Bearer " + self.api_key
        req = Request(self.base_url + "/audio/transcriptions", data=b"".join(chunks),
                      headers=headers, method="POST")
        try:
            with _open_local(req, timeout=self.timeout_seconds) as response:
                raw = response.read(_MAX_RESPONSE_BYTES + 1)
        except (HTTPError, URLError, TimeoutError, OSError) as exc:
            raise RuntimeError("Local ASR inference request failed.") from exc
        if len(raw) > _MAX_RESPONSE_BYTES:
            raise RuntimeError("Local ASR returned an oversized response.")
        try:
            result = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise RuntimeError("Local ASR returned invalid JSON.") from exc
        transcript = result.get("text") if isinstance(result, dict) else None
        if not isinstance(transcript, str) or len(transcript) > 100_000:
            raise RuntimeError("Local ASR response is missing a valid transcript.")
        return PerceptionResult(self.provider_id, self.model_id, transcript, transcript=transcript)


class OpenAICompatibleOmniProvider:
    """Local Qwen3-Omni/vLLM-Omni adapter for mixed image, audio and video input."""

    def __init__(self, model_id: str = "Qwen/Qwen3-Omni-30B-A3B-Instruct", *,
                 base_url: str = "http://127.0.0.1:8091/v1",
                 api_key: str | None = "EMPTY", timeout_seconds: int = 900):
        if not isinstance(model_id, str) or not model_id.strip() or len(model_id) > 200:
            raise ValueError("A model identifier is required.")
        if not isinstance(timeout_seconds, int) or isinstance(timeout_seconds, bool) or not 1 <= timeout_seconds <= _MAX_TIMEOUT_SECONDS:
            raise ValueError("Timeout must be between 1 and 1800 seconds.")
        self.provider_id = "local-qwen3-omni"
        self.model_id = model_id.strip()
        self.capabilities = frozenset({
            Capability.VISION, Capability.AUDIO_UNDERSTANDING,
            Capability.VIDEO_UNDERSTANDING, Capability.MULTIMODAL_REASONING,
        })
        self.base_url = _local_base_url(base_url)
        self.api_key = _validate_api_key(api_key)
        self.timeout_seconds = timeout_seconds

    def analyze(self, request: PerceptionRequest) -> PerceptionResult:
        if not request.required_capabilities.issubset(self.capabilities):
            raise ValueError("Qwen3-Omni adapter does not declare all requested capabilities.")
        if request.task_kind not in {"image", "audio", "video"}:
            raise ValueError("Unsupported Qwen3-Omni task kind.")
        if len(request.media) > 32 or sum(len(m.data) for m in request.media) > _MAX_VISION_REQUEST_BYTES:
            raise ValueError("Omni request exceeds the local adapter media budget.")
        content = []
        for media in request.media:
            encoded = base64.b64encode(media.data).decode("ascii")
            data_url = f"data:{media.mime_type};base64,{encoded}"
            if media.mime_type.startswith("image/"):
                if media.timestamp_seconds is not None:
                    content.append({"type": "text", "text": f"Video frame timestamp: {media.timestamp_seconds:.3f} seconds."})
                content.append({"type": "image_url", "image_url": {"url": data_url}})
            elif media.mime_type.startswith("audio/"):
                content.append({"type": "audio_url", "audio_url": {"url": data_url}})
            elif media.mime_type.startswith("video/"):
                content.append({"type": "video_url", "video_url": {"url": data_url, "num_frames": 32}})
            else:
                raise ValueError("Qwen3-Omni adapter received an unsupported media type.")
        content.append({"type": "text", "text": request.prompt or "Understand the supplied media and answer accurately."})
        payload = {
            "model": self.model_id,
            "messages": [{"role": "user", "content": content}],
            "modalities": ["text"],
            "sampling_params_list": [
                {"temperature": 0.4, "top_p": 0.9, "top_k": 1, "max_tokens": 16384,
                 "detokenize": True, "repetition_penalty": 1.05, "stop_token_ids": [151645]},
                {"temperature": 0.9, "top_k": 50, "max_tokens": 4096,
                 "detokenize": False, "repetition_penalty": 1.05, "stop_token_ids": [2150]},
                {"temperature": 0.0, "top_p": 1.0, "top_k": -1, "max_tokens": 65536,
                 "detokenize": True, "repetition_penalty": 1.1},
            ],
            "mm_processor_kwargs": {"use_audio_in_video": True} if request.task_kind == "video" else {},
        }
        result = _post_json(self.base_url + "/chat/completions", payload,
                            self.timeout_seconds, self.api_key)
        try:
            text = result["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise RuntimeError("Local omni model response is missing assistant content.") from exc
        if isinstance(text, list):
            text = "\\n".join(str(item.get("text", "")) for item in text if isinstance(item, dict))
        if not isinstance(text, str) or len(text) > 100_000:
            raise RuntimeError("Local omni model returned invalid or oversized text.")
        return PerceptionResult(self.provider_id, self.model_id, text)
