"""MausBot's provider-neutral multi-agent control plane."""

from .opencode import OpenCodeHTTPAdapter
from .models import OpenAICompatibleChatAdapter
from .hermes import HermesCLIAdapter
from .aider import AiderCLIAdapter
from .queue_adapter import HermesQueueAdapter, AiderQueueAdapter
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
    "MausBotCoordinator", "MausBotRegistry", "MausBotRouter", "OpenCodeHTTPAdapter", "OpenAICompatibleChatAdapter", "HermesCLIAdapter", "HermesQueueAdapter", "AiderCLIAdapter", "AiderQueueAdapter",
]
