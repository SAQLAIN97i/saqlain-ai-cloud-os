"""Small in-process API credential registry.

This is an authentication foundation for trusted server-side deployments.
It is not a login/session system and does not provide per-user data isolation.
"""
from __future__ import annotations

import hmac
from dataclasses import dataclass
from typing import Mapping


@dataclass(frozen=True)
class Actor:
    """Server-defined identity associated with one API credential."""

    actor_id: str
    role: str = "user"

    def __post_init__(self) -> None:
        if not isinstance(self.actor_id, str) or not self.actor_id.strip() or len(self.actor_id) > 120:
            raise ValueError("Actor ID must contain 1–120 characters.")
        if self.role not in {"user", "admin", "service"}:
            raise ValueError("Unsupported actor role.")


class TokenAuthenticator:
    """Resolve bearer tokens to server-defined actors using constant-time checks."""

    def __init__(self, credentials: Mapping[str, Actor]):
        if not isinstance(credentials, Mapping) or not credentials:
            raise ValueError("At least one API credential is required.")
        normalized: list[tuple[str, Actor]] = []
        for token, actor in credentials.items():
            if not isinstance(token, str) or len(token) < 32:
                raise ValueError("API credentials must be strings of at least 32 characters.")
            if not isinstance(actor, Actor):
                raise ValueError("Each credential must map to an Actor.")
            normalized.append((token, actor))
        self._credentials = tuple(normalized)

    def authenticate(self, authorization: str) -> Actor | None:
        if not isinstance(authorization, str) or not authorization.startswith("Bearer "):
            return None
        supplied = authorization[7:]
        matched: Actor | None = None
        # Check every configured credential rather than returning on first match.
        for token, actor in self._credentials:
            if hmac.compare_digest(supplied, token):
                matched = actor
        return matched
