"""Optional model-provider adapters. No provider is enabled by default."""
from src.multimodal.providers.openai_compatible import (
    OpenAICompatibleASRProvider,
    OpenAICompatibleOmniProvider,
    OpenAICompatibleVisionProvider,
)

__all__ = ["OpenAICompatibleASRProvider", "OpenAICompatibleOmniProvider", "OpenAICompatibleVisionProvider"]
