"""Optional model-provider adapters. No provider is enabled by default."""
from src.multimodal.providers.tts import MossTTSProvider, SpeechSynthesisResult
from src.multimodal.providers.openai_compatible import (
    OpenAICompatibleASRProvider,
    OpenAICompatibleOmniProvider,
    OpenAICompatibleVisionProvider,
)

__all__ = ["MossTTSProvider", "SpeechSynthesisResult", "OpenAICompatibleASRProvider", "OpenAICompatibleOmniProvider", "OpenAICompatibleVisionProvider"]
