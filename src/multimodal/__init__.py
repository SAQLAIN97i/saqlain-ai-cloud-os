"""Provider-neutral multimodal perception contracts and orchestration."""
from src.multimodal.config import (
    build_local_ffmpeg_renderer,
    build_local_provider_router,
    build_local_tts_provider,
    build_local_tts_renderer_adapter,
)
from src.multimodal.models import Capability, MediaPart, PerceptionRequest, PerceptionResult
from src.multimodal.pipeline import PerceptionService
from src.multimodal.voice_library import VoiceLibraryStore
from src.multimodal.providers.tts import MossTTSProvider, MossTTSRendererAdapter
from src.multimodal.router import ProviderRegistration, ProviderRouter

__all__ = [
    "Capability", "MediaPart", "PerceptionRequest", "PerceptionResult",
    "PerceptionService", "ProviderRouter", "ProviderRegistration",
    "MossTTSProvider", "MossTTSRendererAdapter",
    "build_local_provider_router", "build_local_tts_provider",
    "build_local_tts_renderer_adapter", "build_local_ffmpeg_renderer",
    "VoiceLibraryStore",
]
