"""OpenClaw Gateway adapter using its local OpenAI-compatible chat endpoint."""
from __future__ import annotations

import hashlib
import json
import re
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, new_url):
        return None


_OPENER = build_opener(ProxyHandler({}), _NoRedirect())


def _open_local(request, timeout=120):
    return _OPENER.open(request, timeout=timeout)


class OpenClawHTTPAdapter:
    """Invoke a configured OpenClaw agent over a loopback-only Gateway endpoint."""

    def __init__(
        self, base_url: str, api_token: str, *, agent_id: str = "main",
        model: str = "openclaw/default", timeout_seconds: int = 900,
        max_response_bytes: int = 8_000_000, http_open=_open_local,
    ):
        parsed = urlsplit(base_url)
        if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost", "::1"} or parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError("OpenClaw Gateway must use a loopback HTTP URL.")
        if not isinstance(api_token, str) or not api_token.strip() or len(api_token) > 4096:
            raise ValueError("api_token must be a non-empty Gateway token.")
        if not isinstance(agent_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", agent_id):
            raise ValueError("agent_id must be a valid OpenClaw agent ID.")
        if not isinstance(model, str) or not re.fullmatch(r"openclaw/(?:default|[A-Za-z0-9_-]{1,64})", model):
            raise ValueError("model must be openclaw/default or an OpenClaw agent target.")
        if not isinstance(timeout_seconds, int) or isinstance(timeout_seconds, bool) or not 1 <= timeout_seconds <= 3600:
            raise ValueError("timeout_seconds must be between 1 and 3600.")
        if not isinstance(max_response_bytes, int) or isinstance(max_response_bytes, bool) or not 1024 <= max_response_bytes <= 32_000_000:
            raise ValueError("max_response_bytes must be between 1024 and 32000000.")
        if not callable(http_open):
            raise ValueError("http_open must be callable.")
        self.url = base_url.rstrip("/") + "/chat/completions"
        self.api_token = api_token
        self.agent_id = agent_id
        self.model = model
        self.timeout_seconds = timeout_seconds
        self.max_response_bytes = max_response_bytes
        self.http_open = http_open

    def execute(self, payload: dict, context: dict | None = None) -> dict:
        if not isinstance(payload, dict) or (context is not None and not isinstance(context, dict)):
            raise ValueError("payload and context must be objects.")
        prompt = payload.get("prompt") or payload.get("task") or payload.get("description") or payload.get("title")
        if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 60_000:
            raise ValueError("A prompt of 1 to 60000 characters is required.")
        owner_id = payload.get("__job_owner_id") or (context or {}).get("owner_id")
        task_id = payload.get("task_id") or payload.get("id")
        if not isinstance(owner_id, str) or not owner_id.strip() or not isinstance(task_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", task_id):
            raise ValueError("A trusted owner ID and task ID are required.")
        owner_hash = hashlib.sha256(owner_id.encode("utf-8")).hexdigest()[:16]
        session_key = f"mausbot:{owner_hash}:{task_id}"
        body = json.dumps({
            "model": self.model,
            "messages": [{"role": "user", "content": prompt.strip()}],
            "user": session_key,
            "stream": False,
            "temperature": 0.2,
            "max_tokens": 4096,
        }).encode("utf-8")
        if len(body) > 100_000:
            raise ValueError("OpenClaw request exceeds the configured size limit.")
        request = Request(
            self.url, data=body, method="POST",
            headers={
                "Authorization": "Bearer " + self.api_token,
                "Content-Type": "application/json",
                "Accept": "application/json",
                "x-openclaw-agent-id": self.agent_id,
                "x-openclaw-session-key": session_key,
            },
        )
        try:
            with self.http_open(request, timeout=self.timeout_seconds) as response:
                raw = response.read(self.max_response_bytes + 1)
        except HTTPError as exc:
            raise RuntimeError(f"OpenClaw Gateway returned HTTP {exc.code}.") from None
        except (URLError, TimeoutError, OSError) as exc:
            raise RuntimeError(f"OpenClaw Gateway is unavailable: {type(exc).__name__}.") from None
        if len(raw) > self.max_response_bytes:
            raise RuntimeError("OpenClaw response exceeded the configured size limit.")
        try:
            result = json.loads(raw.decode("utf-8"))
            text = result["choices"][0]["message"]["content"]
        except (UnicodeDecodeError, json.JSONDecodeError, KeyError, IndexError, TypeError):
            raise RuntimeError("OpenClaw returned an invalid chat-completion response.") from None
        if not isinstance(text, str) or not text.strip():
            raise RuntimeError("OpenClaw returned an empty assistant response.")
        return {
            "provider": "openclaw", "agent_id": self.agent_id,
            "model": self.model, "session_key": session_key, "text": text.strip(),
        }
