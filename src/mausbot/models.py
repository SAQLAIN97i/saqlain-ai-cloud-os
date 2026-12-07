"""Safe OpenAI-compatible chat adapter for local open-weight model servers."""
from __future__ import annotations

import json
import math
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class OpenAICompatibleChatAdapter:
    """Call a configured OpenAI-compatible chat-completions endpoint."""

    def __init__(
        self, base_url: str, model_name: str, *,
        data_policy: str = "local", api_key: str | None = None,
        allow_remote: bool = False, timeout_seconds: int = 180,
        max_response_bytes: int = 4_000_000, http_open: Callable | None = None,
    ):
        parsed = urlsplit(base_url)
        if parsed.username or parsed.password or parsed.query or parsed.fragment or not parsed.hostname:
            raise ValueError("Model endpoint must be a credential-free HTTP(S) URL.")
        if data_policy not in {"local", "remote"}:
            raise ValueError("data_policy must be local or remote.")
        if data_policy == "local" and (
            parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost", "::1", "llama", "localai"}
        ):
            raise ValueError("Local model endpoints must use HTTP loopback or trusted in-network service addresses.")
        if data_policy == "remote" and (parsed.scheme != "https" or allow_remote is not True):
            raise ValueError("Remote model endpoints require HTTPS and explicit deployment consent.")
        if not isinstance(model_name, str) or not model_name.strip() or len(model_name) > 200:
            raise ValueError("model_name must be a non-empty string of at most 200 characters.")
        if api_key is not None and (not isinstance(api_key, str) or not api_key or len(api_key) > 4096 or any(ord(ch) < 32 for ch in api_key)):
            raise ValueError("api_key must be a non-empty secret of at most 4096 characters.")
        if not isinstance(timeout_seconds, int) or isinstance(timeout_seconds, bool) or not 1 <= timeout_seconds <= 3600:
            raise ValueError("timeout_seconds must be between 1 and 3600.")
        if not isinstance(max_response_bytes, int) or isinstance(max_response_bytes, bool) or not 1024 <= max_response_bytes <= 32_000_000:
            raise ValueError("max_response_bytes must be between 1024 and 32000000.")
        self.base_url = base_url.rstrip("/")
        self.model_name = model_name.strip()
        self.data_policy = data_policy
        self.api_key = api_key
        self.allow_remote = allow_remote
        self.timeout_seconds = timeout_seconds
        self.max_response_bytes = max_response_bytes
        if http_open is None:
            opener = build_opener(ProxyHandler({}), _NoRedirect())
            self.http_open = opener.open
        else:
            self.http_open = http_open

    @staticmethod
    def _validate_messages(messages: Any) -> list[dict[str, str]]:
        if not isinstance(messages, list) or not 1 <= len(messages) <= 100:
            raise ValueError("messages must contain between 1 and 100 entries.")
        normalized = []
        for item in messages:
            if not isinstance(item, dict) or set(item) - {"role", "content"}:
                raise ValueError("Each message must contain only role and content.")
            role, content = item.get("role"), item.get("content")
            if role not in {"system", "user", "assistant"}:
                raise ValueError("Message role must be system, user or assistant.")
            if not isinstance(content, str) or not content.strip() or len(content) > 200_000:
                raise ValueError("Message content must be non-empty text of at most 200000 characters.")
            normalized.append({"role": role, "content": content})
        return normalized

    @staticmethod
    def _extract_text(value: Any) -> str:
        if isinstance(value, str):
            return value.strip()
        if isinstance(value, list):
            return "".join(
                item.get("text", "") for item in value
                if isinstance(item, dict) and item.get("type") == "text" and isinstance(item.get("text"), str)
            ).strip()
        return ""

    def complete(
        self, messages: list[dict[str, str]], *,
        allow_remote: bool = False, data_classification: str = "internal",
        temperature: float = 0.2, max_tokens: int = 2048,
    ) -> dict[str, Any]:
        messages = self._validate_messages(messages)
        if data_classification not in {"public", "internal", "private"}:
            raise ValueError("Unsupported data classification.")
        if not isinstance(allow_remote, bool):
            raise ValueError("allow_remote must be a boolean consent flag.")
        if self.data_policy == "remote" and (
            self.allow_remote is not True or allow_remote is not True or data_classification == "private"
        ):
            raise PermissionError("Remote model use requires per-request consent and non-private data.")
        if not isinstance(temperature, (int, float)) or isinstance(temperature, bool) or not math.isfinite(temperature) or not 0 <= temperature <= 2:
            raise ValueError("temperature must be between 0 and 2.")
        if not isinstance(max_tokens, int) or isinstance(max_tokens, bool) or not 1 <= max_tokens <= 131072:
            raise ValueError("max_tokens must be between 1 and 131072.")

        endpoint = self.base_url
        if not endpoint.endswith("/v1"):
            endpoint += "/v1"
        url = endpoint + "/chat/completions"
        body = json.dumps({
            "model": self.model_name, "messages": messages,
            "temperature": float(temperature), "max_tokens": max_tokens,
            "stream": False,
        }).encode("utf-8")
        headers = {"Accept": "application/json", "Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = "Bearer " + self.api_key
        request = Request(url, data=body, method="POST", headers=headers)
        try:
            with self.http_open(request, timeout=self.timeout_seconds) as response:
                status = getattr(response, "status", None)
                if status is None:
                    status = response.getcode()
                raw = response.read(self.max_response_bytes + 1)
        except HTTPError as exc:
            raise RuntimeError(f"Model provider returned HTTP {exc.code}.") from None
        except (URLError, OSError, TimeoutError):
            raise RuntimeError("Configured model provider is unavailable or timed out.") from None
        if len(raw) > self.max_response_bytes:
            raise RuntimeError("Model provider response exceeded the configured size limit.")
        if status != 200:
            raise RuntimeError(f"Model provider returned unexpected HTTP status {status}.")
        try:
            response_data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise RuntimeError("Model provider returned invalid JSON.") from None
        try:
            choice = response_data["choices"][0]
            message = choice["message"]
            text = self._extract_text(message.get("content"))
        except (KeyError, IndexError, TypeError):
            raise RuntimeError("Model provider returned an unsupported chat response.") from None
        if not text:
            raise RuntimeError("Model provider returned no assistant text.")
        return {
            "provider": "openai-compatible",
            "model": response_data.get("model", self.model_name),
            "text": text,
            "finish_reason": choice.get("finish_reason"),
            "usage": response_data.get("usage"),
        }
