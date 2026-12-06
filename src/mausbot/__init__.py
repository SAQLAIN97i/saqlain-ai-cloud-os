"""MausBot's provider-neutral multi-agent control plane."""

from .opencode import OpenCodeHTTPAdapter
from .control import (
    AGENT_CATALOG,
    MODEL_CATALOG,
    AgentAdapter,
    MausBotCoordinator,
    MausBotRegistry,
    MausBotRouter,
)

__all__ = [
    "AGENT_CATALOG", "MODEL_CATALOG", "AgentAdapter",
    "MausBotCoordinator", "MausBotRegistry", "MausBotRouter", "OpenCodeHTTPAdapter",
]
