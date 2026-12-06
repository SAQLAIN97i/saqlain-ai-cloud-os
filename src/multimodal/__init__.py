"""Provider-neutral multimodal perception contracts and orchestration."""
from src.multimodal.image_generation import ComfyUIImageProvider, GeneratedImage, StoryboardImageGenerator, QueuedStoryboardImageAdapter, enqueue_storyboard_image_generation
from src.multimodal.config import build_local_ffmpeg_renderer, build_local_comfy_image_provider, build_local_storyboard_image_generator, build_local_provider_router, build_local_video_extractor, build_local_tts_provider, build_local_tts_renderer_adapter
from src.multimodal.models import Capability, MediaPart, PerceptionRequest, PerceptionResult
from src.multimodal.pipeline import PerceptionService
from src.multimodal.providers.tts import MossTTSProvider, MossTTSRendererAdapter
from src.multimodal.voice_library import VoiceLibraryStore
from src.multimodal.router import ProviderRouter, ProviderRegistration

__all__ = [
    "Capability", "MediaPart", "PerceptionRequest", "PerceptionResult",
    "PerceptionService", "ProviderRouter", "ProviderRegistration",
    "build_local_provider_router", "build_local_video_extractor", "build_local_tts_provider", "build_local_tts_renderer_adapter", "build_local_ffmpeg_renderer", "build_local_comfy_image_provider", "build_local_storyboard_image_generator",
    "ComfyUIImageProvider", "GeneratedImage", "StoryboardImageGenerator", "QueuedStoryboardImageAdapter", "enqueue_storyboard_image_generation", "MossTTSProvider", "MossTTSRendererAdapter", "VoiceLibraryStore",
]
