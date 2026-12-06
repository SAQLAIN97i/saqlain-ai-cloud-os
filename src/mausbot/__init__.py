"""MausBot's provider-neutral multi-agent control plane."""

from .opencode import OpenCodeHTTPAdapter
from .models import OpenAICompatibleChatAdapter
from .hermes import HermesCLIAdapter
from .aider import AiderCLIAdapter
from .openclaw import OpenClawHTTPAdapter
from .openhands import OpenHandsCLIAdapter
from .mcp_agent import MCPToolAgentAdapter
from .queue_adapter import HermesQueueAdapter, AiderQueueAdapter, OpenClawQueueAdapter, OpenHandsQueueAdapter, MCPAgentQueueAdapter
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
    "MausBotCoordinator", "MausBotRegistry", "MausBotRouter", "OpenCodeHTTPAdapter", "OpenAICompatibleChatAdapter", "HermesCLIAdapter", "HermesQueueAdapter", "AiderCLIAdapter", "AiderQueueAdapter", "OpenClawHTTPAdapter", "OpenClawQueueAdapter", "OpenHandsCLIAdapter", "OpenHandsQueueAdapter", "MCPToolAgentAdapter", "MCPAgentQueueAdapter",
]
