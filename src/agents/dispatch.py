"""Allowlisted execution protocols for owner-approved external agent workers."""
from __future__ import annotations

EXECUTABLE_AGENT_PROTOCOLS = frozenset({
    "opencode-http",
    "hermes-cli",
    "aider-cli",
    "openclaw-gateway",
    "openhands-cli",
    "mcp-stdio",
})


def is_executable_agent(agent: object) -> bool:
    """Return true only for a server-registered, reviewed worker protocol."""
    return isinstance(agent, dict) and agent.get("protocol") in EXECUTABLE_AGENT_PROTOCOLS
