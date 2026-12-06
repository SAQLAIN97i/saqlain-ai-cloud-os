"""Optional model-provider adapters. No provider is enabled by default."""
from src.multimodal.providers.openai_compatible import (
    OpenAICompatibleASRProvider,
    OpenAICompatibleVisionProvider,
)

__all__ = ["OpenAICompatibleASRProvider", "OpenAICompatibleVisionProvider"]
