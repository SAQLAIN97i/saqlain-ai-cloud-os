"""Loopback-only adapter for a trusted OpenCode server.

Uses OpenCode's documented HTTP session API. It never accepts a workspace
path, URL, shell command, or model endpoint from a task payload.
"""
from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class OpenCodeHTTPAdapter:
    """Run one prompt through an already-running local OpenCode server."""

    def __init__(
        self, base_url: str, workspace_dir: str | Path, *,
        agent: str | None = None, model: dict[str, str] | None = None,
        password: str | None = None,
        timeout_seconds: int = 900, http_open: Callable | None = None,
        max_response_bytes: int = 8_000_000,
    ):
        parsed = urlsplit(base_url)
        if (
            parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}
            or parsed.username or parsed.password or parsed.query or parsed.fragment
        ):
            raise ValueError("OpenCode must use a loopback-only HTTP server URL.")
        if not isinstance(timeout_seconds, int) or isinstance(timeout_seconds, bool) or not 1 <= timeout_seconds <= 3600:
            raise ValueError("timeout_seconds must be between 1 and 3600.")
        if not isinstance(max_response_bytes, int) or isinstance(max_response_bytes, bool) or not 1024 <= max_response_bytes <= 32_000_000:
            raise ValueError("max_response_bytes must be between 1024 and 32000000.")
        directory = Path(workspace_dir).expanduser()
        if not directory.is_absolute():
            raise ValueError("workspace_dir must be an absolute path.")
        try:
            directory = directory.resolve(strict=True)
        except OSError as exc:
            raise ValueError("workspace_dir must be an existing directory.") from exc
        if not directory.is_dir():
            raise ValueError("workspace_dir must be an existing directory.")
        if agent is not None and (not isinstance(agent, str) or not agent.strip() or len(agent) > 100):
            raise ValueError("agent must be a non-empty name of at most 100 characters.")
        if password is not None and (not isinstance(password, str) or not password or len(password) > 1024 or any(ord(ch) < 32 for ch in password)):
            raise ValueError("password must be a non-empty secret of at most 1024 characters without control characters.")
        if model is not None:
            if not isinstance(model, dict) or set(model) != {"providerID", "modelID"}:
                raise ValueError("model must contain providerID and modelID only.")
            if any(not isinstance(v, str) or not v.strip() or len(v) > 160 for v in model.values()):
                raise ValueError("model providerID and modelID must be non-empty strings.")
        self.base_url = base_url.rstrip("/")
        self.workspace_dir = directory
        self.agent = agent.strip() if agent else None
        self.password = password
        self.model = dict(model) if model else None
        self.timeout_seconds = timeout_seconds
        self.max_response_bytes = max_response_bytes
        if http_open is None:
            opener = build_opener(ProxyHandler({}), _NoRedirect())
            self.http_open = opener.open
        else:
            self.http_open = http_open

    def _request(self, method: str, path: str, body: dict[str, Any] | None = None) -> tuple[int, bytes]:
        data = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers = {"Accept": "application/json"}
        if data is not None:
            headers["Content-Type"] = "application/json"
        if self.password is not None:
            token = base64.b64encode(("opencode:" + self.password).encode("utf-8")).decode("ascii")
            headers["Authorization"] = "Basic " + token
        request = Request(self.base_url + path, data=data, method=method, headers=headers)
        try:
            with self.http_open(request, timeout=self.timeout_seconds) as response:
                status = getattr(response, "status", None)
                if status is None:
                    status = response.getcode()
                raw = response.read(self.max_response_bytes + 1)
        except HTTPError as exc:
            raise RuntimeError(f"OpenCode request failed with HTTP {exc.code}.") from None
        except (URLError, OSError, TimeoutError) as exc:
            raise RuntimeError("OpenCode local server is unavailable or timed out.") from None
        if len(raw) > self.max_response_bytes:
            raise RuntimeError("OpenCode response exceeded the configured size limit.")
        if status not in {200, 201, 202, 204}:
            raise RuntimeError(f"OpenCode returned unexpected HTTP status {status}.")
        return status, raw

    @staticmethod
    def _json(raw: bytes) -> Any:
        if not raw:
            return {}
        try:
            return json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise RuntimeError("OpenCode returned an invalid JSON response.") from None

    @staticmethod
    def _assistant_text(messages: Any) -> str:
        if isinstance(messages, dict):
            rows = messages.get("items", messages.get("messages", []))
        else:
            rows = messages
        if not isinstance(rows, list):
            raise RuntimeError("OpenCode returned an invalid message list.")
        for row in rows:
            if not isinstance(row, dict):
                continue
            info = row.get("info", row)
            if not isinstance(info, dict) or info.get("role") != "assistant":
                continue
            parts = row.get("parts", [])
            if not isinstance(parts, list):
                continue
            text = "".join(
                part.get("text", "") for part in parts
                if isinstance(part, dict) and part.get("type") == "text" and isinstance(part.get("text"), str)
            ).strip()
            if text:
                return text
        raise RuntimeError("OpenCode completed without returning assistant text.")

    def execute(self, payload: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(payload, dict) or not isinstance(context, dict):
            raise ValueError("payload and context must be objects.")
        prompt = payload.get("prompt")
        if prompt is None:
            prompt = payload.get("task") or payload.get("description") or payload.get("title")
        if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 60_000:
            raise ValueError("A prompt of 1 to 60000 characters is required.")
        title = "MausBot " + prompt.strip().splitlines()[0][:100]
        query = "?" + urlencode({"location[directory]": str(self.workspace_dir)})
        _, created_raw = self._request("POST", "/api/session" + query, {"title": title})
        created = self._json(created_raw)
        session_id = created.get("id") if isinstance(created, dict) else None
        if not isinstance(session_id, str) or not session_id or len(session_id) > 160 or "/" in session_id:
            raise RuntimeError("OpenCode did not return a valid session ID.")

        message: dict[str, Any] = {"parts": [{"type": "text", "text": prompt.strip()}]}
        if self.agent:
            message["agent"] = self.agent
        if self.model:
            message["model"] = self.model
        self._request("POST", f"/api/session/{session_id}/prompt", message)
        # This endpoint is experimental in OpenCode; keep it isolated in the
        # adapter so it can be replaced when the upstream API stabilizes.
        self._request("POST", f"/api/experimental/session/{session_id}/wait")
        _, messages_raw = self._request(
            "GET", f"/api/session/{session_id}/message?limit=20&order=desc&type=assistant"
        )
        text = self._assistant_text(self._json(messages_raw))
        return {
            "provider": "opencode", "session_id": session_id,
            "text": text, "workspace": str(self.workspace_dir),
        }
