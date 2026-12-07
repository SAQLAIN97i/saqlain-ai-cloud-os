"""Explicit opt-in configuration for local open-model inference providers."""
from __future__ import annotations

import json
import os
from pathlib import Path
from collections.abc import Callable, Mapping

from src.multimodal.providers.openai_compatible import (
    OpenAICompatibleASRProvider,
    OpenAICompatibleOmniProvider,
    OpenAICompatibleVisionProvider,
)
from src.multimodal.router import ProviderRegistration, ProviderRouter
from src.multimodal.providers.tts import MossTTSProvider, MossTTSRendererAdapter
from src.video.assets import MediaAssetStore
from src.multimodal.voice_library import VoiceLibraryStore
from src.multimodal.image_generation import ComfyUIImageProvider, LocalAIImageProvider, StoryboardImageGenerator
from src.multimodal.video_extractor import FFmpegVideoExtractor
from src.video.projects import VideoProjectStore


def _enabled(env: Mapping[str, str], key: str) -> bool:
    value = env.get(key, "0").strip().lower()
    if value in {"1", "true", "yes", "on"}:
        return True
    if value in {"0", "false", "no", "off", ""}:
        return False
    raise ValueError(f"{key} must be a boolean environment value.")


def build_local_provider_router(environ: Mapping[str, str] | None = None) -> ProviderRouter:
    """Build only providers explicitly enabled by deployment environment.

    Every bundled adapter is loopback-only. No hosted endpoint is configured by
    default, and the router does not silently enable a paid provider.
    """
    env = os.environ if environ is None else environ
    registrations = []
    if _enabled(env, "SAQLAIN_OMNI_ENABLED"):
        registrations.append(ProviderRegistration(
            OpenAICompatibleOmniProvider(
                env.get("SAQLAIN_OMNI_MODEL_ID", "Qwen/Qwen3-Omni-30B-A3B-Instruct"),
                base_url=env.get("SAQLAIN_OMNI_BASE_URL", "http://127.0.0.1:8091/v1"),
                api_key=env.get("SAQLAIN_OMNI_API_KEY") or env.get("LOCALAI_API_KEY") or "EMPTY",
                timeout_seconds=int(env.get("SAQLAIN_OMNI_TIMEOUT_SECONDS", "900")),
            ),
            data_policy="local",
            priority=10,
        ))
    if _enabled(env, "SAQLAIN_ASR_ENABLED"):
        registrations.append(ProviderRegistration(
            OpenAICompatibleASRProvider(
                env.get("SAQLAIN_ASR_MODEL_ID", "Qwen/Qwen3-ASR-1.7B"),
                base_url=env.get("SAQLAIN_ASR_BASE_URL", "http://127.0.0.1:8001/v1"),
                api_key=env.get("SAQLAIN_ASR_API_KEY") or env.get("LOCALAI_API_KEY") or "EMPTY",
                timeout_seconds=int(env.get("SAQLAIN_ASR_TIMEOUT_SECONDS", "180")),
            ),
            data_policy="local",
            priority=20,
        ))
    if _enabled(env, "SAQLAIN_VISION_ENABLED"):
        registrations.append(ProviderRegistration(
            OpenAICompatibleVisionProvider(
                env.get("SAQLAIN_VISION_MODEL_ID", "Qwen/Qwen3-VL-8B-Instruct"),
                base_url=env.get("SAQLAIN_VISION_BASE_URL", "http://127.0.0.1:8000/v1"),
                api_key=env.get("SAQLAIN_VISION_API_KEY") or env.get("LOCALAI_API_KEY") or "EMPTY",
                timeout_seconds=int(env.get("SAQLAIN_VISION_TIMEOUT_SECONDS", "120")),
            ),
            data_policy="local",
            priority=5,
        ))
    return ProviderRouter(registrations)


def build_local_video_extractor(environ: Mapping[str, str] | None = None) -> FFmpegVideoExtractor | None:
    """Enable file-based FFmpeg sampling only on a trusted worker host."""
    env = os.environ if environ is None else environ
    if not _enabled(env, "SAQLAIN_VIDEO_EXTRACTOR_ENABLED"):
        return None
    return FFmpegVideoExtractor(
        ffmpeg_binary=env.get("SAQLAIN_FFMPEG_BINARY", "ffmpeg"),
        ffprobe_binary=env.get("SAQLAIN_FFPROBE_BINARY", "ffprobe"),
        max_frames=int(env.get("SAQLAIN_VIDEO_MAX_FRAMES", "12")),
        frame_width=int(env.get("SAQLAIN_VIDEO_FRAME_WIDTH", "640")),
        max_total_bytes=int(env.get("SAQLAIN_VIDEO_MAX_TOTAL_BYTES", "12000000")),
        audio_sample_seconds=int(env.get("SAQLAIN_VIDEO_AUDIO_SAMPLE_SECONDS", "30")),
        timeout_seconds=int(env.get("SAQLAIN_VIDEO_EXTRACTION_TIMEOUT_SECONDS", "300")),
    )


def build_local_tts_provider(assets: MediaAssetStore, environ: Mapping[str, str] | None = None) -> MossTTSProvider | None:
    """Build MOSS-TTS only when explicitly enabled in the deployment environment."""
    env = os.environ if environ is None else environ
    if not _enabled(env, "SAQLAIN_TTS_ENABLED"):
        return None
    return MossTTSProvider(
        assets,
        env.get("SAQLAIN_TTS_MODEL_ID", "OpenMOSS-Team/MOSS-TTS-Local-Transformer-v1.5"),
        base_url=env.get("SAQLAIN_TTS_BASE_URL", "http://127.0.0.1:8002"),
        api_key=env.get("SAQLAIN_TTS_API_KEY") or env.get("LOCALAI_API_KEY") or "EMPTY",
        timeout_seconds=int(env.get("SAQLAIN_TTS_TIMEOUT_SECONDS", "900")),
    )


def build_local_tts_renderer_adapter(
    assets: MediaAssetStore,
    owner_id: str | None = None,
    environ: Mapping[str, str] | None = None,
    *,
    voice_profiles: dict[str, dict] | Callable[[str], dict[str, dict]] | None = None,
) -> MossTTSRendererAdapter | None:
    """Build a MOSS-TTS adapter; owner may be supplied per render job."""
    env = os.environ if environ is None else environ
    provider = build_local_tts_provider(assets, env)
    if provider is None:
        return None
    return MossTTSRendererAdapter(
        provider,
        owner_id,
        voice_profiles=voice_profiles,
        voice_library=VoiceLibraryStore(
            env.get("VOICE_LIBRARY_PATH", "data/voice-library.json"),
            assets,
        ),
        default_language=env.get("SAQLAIN_TTS_DEFAULT_LANGUAGE") or None,
    )


def build_local_ffmpeg_renderer(
    assets: MediaAssetStore,
    environ: Mapping[str, str] | None = None,
    *,
    ffmpeg_binary: str = "ffmpeg",
    voice_profiles: dict[str, dict] | Callable[[str], dict[str, dict]] | None = None,
):
    """Build a shared FFmpeg renderer with owner-aware persistent MOSS voices."""
    from src.video.ffmpeg_renderer import FFmpegRenderer

    env = os.environ if environ is None else environ
    synthesizer = build_local_tts_renderer_adapter(
        assets, None, env, voice_profiles=voice_profiles
    )
    return FFmpegRenderer(ffmpeg_binary=ffmpeg_binary, speech_synthesizer=synthesizer)


def build_local_comfy_image_provider(environ: Mapping[str, str] | None = None) -> ComfyUIImageProvider | LocalAIImageProvider | None:
    """Build the selected trusted local image backend only when explicitly enabled."""
    env = os.environ if environ is None else environ
    if not _enabled(env, "SAQLAIN_IMAGE_ENABLED"):
        return None
    image_provider = env.get("SAQLAIN_IMAGE_PROVIDER", "comfyui").strip().lower()
    if image_provider == "localai":
        return LocalAIImageProvider(
            env.get("SAQLAIN_IMAGE_MODEL_ID", "stable-diffusion-3-medium"),
            base_url=env.get("SAQLAIN_IMAGE_BASE_URL", "http://localai:8080"),
            api_key=env.get("SAQLAIN_IMAGE_API_KEY") or env.get("LOCALAI_API_KEY") or None,
            timeout_seconds=int(env.get("SAQLAIN_IMAGE_TIMEOUT_SECONDS", "900")),
        )
    if image_provider != "comfyui":
        raise ValueError("SAQLAIN_IMAGE_PROVIDER must be comfyui or localai.")
    workflow_path = Path(env.get("SAQLAIN_IMAGE_WORKFLOW_PATH", "")).expanduser()
    if not workflow_path.is_absolute():
        raise ValueError("SAQLAIN_IMAGE_WORKFLOW_PATH must be an absolute trusted path.")
    try:
        if not workflow_path.is_file() or workflow_path.stat().st_size > 2_000_000:
            raise ValueError("ComfyUI workflow file is missing or exceeds 2 MB.")
        workflow = json.loads(workflow_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError("Unable to read the configured ComfyUI API workflow.") from exc
    if not isinstance(workflow, dict):
        raise ValueError("ComfyUI workflow file must contain an API-format JSON object.")
    prompt_node = env.get("SAQLAIN_IMAGE_PROMPT_NODE_ID", "")
    if not prompt_node:
        raise ValueError("SAQLAIN_IMAGE_PROMPT_NODE_ID is required when image generation is enabled.")
    return ComfyUIImageProvider(
        workflow,
        prompt_node_id=prompt_node,
        model_id=env.get("SAQLAIN_IMAGE_MODEL_ID", "black-forest-labs/FLUX.1-schnell"),
        base_url=env.get("SAQLAIN_IMAGE_BASE_URL", "http://127.0.0.1:8188"),
        api_key=env.get("SAQLAIN_IMAGE_API_KEY") or None,
        prompt_input=env.get("SAQLAIN_IMAGE_PROMPT_INPUT", "text"),
        negative_prompt_node_id=env.get("SAQLAIN_IMAGE_NEGATIVE_NODE_ID") or None,
        negative_prompt_input=env.get("SAQLAIN_IMAGE_NEGATIVE_INPUT", "text"),
        size_node_id=env.get("SAQLAIN_IMAGE_SIZE_NODE_ID") or None,
        width_input=env.get("SAQLAIN_IMAGE_WIDTH_INPUT", "width"),
        height_input=env.get("SAQLAIN_IMAGE_HEIGHT_INPUT", "height"),
        seed_node_id=env.get("SAQLAIN_IMAGE_SEED_NODE_ID") or None,
        seed_input=env.get("SAQLAIN_IMAGE_SEED_INPUT", "seed"),
        timeout_seconds=int(env.get("SAQLAIN_IMAGE_TIMEOUT_SECONDS", "900")),
        poll_interval_seconds=float(env.get("SAQLAIN_IMAGE_POLL_SECONDS", "1")),
    )


def build_local_storyboard_image_generator(
    projects: VideoProjectStore,
    assets: MediaAssetStore,
    environ: Mapping[str, str] | None = None,
) -> StoryboardImageGenerator | None:
    """Build the queued storyboard image generator when ComfyUI is explicitly enabled."""
    provider = build_local_comfy_image_provider(environ)
    if provider is None:
        return None
    return StoryboardImageGenerator(projects, assets, provider)
