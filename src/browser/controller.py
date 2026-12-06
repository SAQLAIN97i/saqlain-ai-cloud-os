"""Policy checks and adapter contract for controlled browser automation.

A concrete browser runtime must be injected by the trusted host process.
"""
from __future__ import annotations

import ipaddress
import socket
from dataclasses import dataclass
from typing import Protocol
from urllib.parse import urlsplit


MAX_PAGE_TEXT = 20000
MAX_SELECTOR_LENGTH = 500
MAX_INPUT_LENGTH = 4000


@dataclass(frozen=True)
class BrowserPolicy:
    allowed_domains: tuple[str, ...] = ()
    require_https: bool = True

    def validate_url(self, url: str) -> str:
        if not isinstance(url, str) or not url or len(url) > 2048:
            raise ValueError("A valid URL of at most 2048 characters is required.")
        parsed = urlsplit(url)
        if parsed.scheme.lower() != ("https" if self.require_https else parsed.scheme.lower()):
            raise ValueError("Only HTTPS navigation is permitted.")
        if parsed.scheme.lower() not in {"https"}:
            raise ValueError("Unsupported URL scheme.")
        if parsed.username or parsed.password:
            raise ValueError("URLs containing embedded credentials are not allowed.")
        if not parsed.hostname:
            raise ValueError("URL must include a hostname.")
        if parsed.port not in (None, 443):
            raise ValueError("Only the standard HTTPS port is permitted.")
        host = parsed.hostname.rstrip(".").lower()
        if host == "localhost" or host.endswith(".localhost") or host.endswith(".local"):
            raise ValueError("Local network destinations are not allowed.")
        try:
            addresses = {ipaddress.ip_address(host)}
        except ValueError:
            try:
                infos = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
            except OSError as exc:
                raise ValueError("Hostname could not be resolved.") from exc
            addresses = {ipaddress.ip_address(info[4][0]) for info in infos}
        if not addresses or any(not address.is_global for address in addresses):
            raise ValueError("Private, reserved or non-public network destinations are not allowed.")
        if self.allowed_domains and not any(
            host == domain or host.endswith("." + domain)
            for domain in self.allowed_domains
        ):
            raise ValueError("This domain is not on the browser allowlist.")
        return url


class BrowserAdapter(Protocol):
    """Trusted runtime interface; implementations must enforce navigation policy too."""

    @property
    def current_url(self) -> str: ...

    def navigate(self, url: str) -> None: ...

    def read_page(self, max_chars: int) -> str: ...

    def click(self, selector: str) -> None: ...

    def fill(self, selector: str, value: str) -> None: ...


class BrowserController:
    def __init__(self, adapter: BrowserAdapter, policy: BrowserPolicy | None = None):
        self.adapter = adapter
        self.policy = policy or BrowserPolicy()

    def navigate(self, url: str) -> dict[str, str]:
        safe_url = self.policy.validate_url(url)
        self.adapter.navigate(safe_url)
        current = self.policy.validate_url(self.adapter.current_url)
        return {"url": current}

    def read_page(self, max_chars: int = MAX_PAGE_TEXT) -> dict[str, str]:
        if not isinstance(max_chars, int) or not 1 <= max_chars <= MAX_PAGE_TEXT:
            raise ValueError(f"max_chars must be between 1 and {MAX_PAGE_TEXT}.")
        current = self.policy.validate_url(self.adapter.current_url)
        text = self.adapter.read_page(max_chars)
        if not isinstance(text, str):
            raise RuntimeError("Browser adapter returned invalid page text.")
        return {"url": current, "text": text[:max_chars]}

    def click(self, selector: str) -> dict[str, str]:
        self._validate_selector(selector)
        self.adapter.click(selector)
        current = self.policy.validate_url(self.adapter.current_url)
        return {"url": current}

    def fill(self, selector: str, value: str) -> dict[str, str]:
        self._validate_selector(selector)
        if not isinstance(value, str) or len(value) > MAX_INPUT_LENGTH:
            raise ValueError(f"Input value must be a string of at most {MAX_INPUT_LENGTH} characters.")
        self.adapter.fill(selector, value)
        current = self.policy.validate_url(self.adapter.current_url)
        return {"url": current}

    @staticmethod
    def _validate_selector(selector: str) -> None:
        if not isinstance(selector, str) or not selector.strip() or len(selector) > MAX_SELECTOR_LENGTH:
            raise ValueError(f"Selector must contain 1–{MAX_SELECTOR_LENGTH} characters.")
