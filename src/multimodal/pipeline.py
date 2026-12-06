"""Owner-scoped image/audio/video perception orchestration.

Video decoding is injected as a trusted host adapter. This module never invokes
shell commands, downloads URLs, or writes uploaded media to caller-selected paths.
"""
from dataclasses import dataclass
import tempfile
from typing import Protocol
from src.multimodal.models import Capability, MediaPart, PerceptionRequest, PerceptionResult
from src.multimodal.router import ProviderRouter
from src.video.assets import MediaAssetStore

MAX_VIDEO_DURATION_SECONDS = 4 * 60 * 60
MAX_VIDEO_FRAMES = 96
MAX_VIDEO_FRAME_BYTES = 8_000_000
MAX_EXTRACTED_AUDIO_BYTES = 64_000_000

@dataclass(frozen=True)
class ExtractedFrame:
    timestamp_seconds: float
    data: bytes
    mime_type: str = "image/jpeg"

@dataclass(frozen=True)
class ExtractedVideo:
    duration_seconds: float
    frames: tuple[ExtractedFrame, ...]
    audio: bytes | None = None
    audio_mime_type: str = "audio/wav"
    warnings: tuple[str, ...] = ()

class VideoExtractor(Protocol):
    def extract(self, video_bytes: bytes, *, max_frames: int) -> ExtractedVideo:
        """Decode bounded frames/audio using a trusted FFmpeg or equivalent runtime."""
        ...

class PerceptionService:
    def __init__(self, assets: MediaAssetStore, router: ProviderRouter, video_extractor: VideoExtractor | None = None):
        self.assets = assets
        self.router = router
        self.video_extractor = video_extractor

    def _asset(self, owner_id: str, asset_id: str):
        found = self.assets.read_bytes(owner_id, asset_id)
        if found is None:
            raise LookupError("Media asset not found.")
        return found

    def _has_provider(self, capabilities: set[Capability], allow_remote: bool) -> bool:
        required = {capability.value for capability in capabilities}
        return any(
            required.issubset(set(item["capabilities"]))
            and (item["data_policy"] == "local" or allow_remote)
            for item in self.router.available()
        )

    @staticmethod
    def _missing_provider_error(capabilities: set[Capability]) -> RuntimeError:
        required = ", ".join(sorted(capability.value for capability in capabilities))
        return RuntimeError(
            f"No configured provider supports all required capabilities ({required}). "
            "Connect a compatible open model adapter; remote media sharing requires explicit consent."
        )

    def analyze_image(self, owner_id: str, asset_id: str, prompt: str, *, allow_remote: bool = False) -> PerceptionResult:
        record, raw = self._asset(owner_id, asset_id)
        if not record["mime_type"].startswith("image/"):
            raise ValueError("The selected asset is not an image.")
        request = PerceptionRequest(owner_id, prompt, frozenset({Capability.VISION}),
                                    (MediaPart(record["mime_type"], raw, label=record["filename"]),), "image")
        return self.router.analyze(request, allow_remote=allow_remote)

    def analyze_audio(self, owner_id: str, asset_id: str, prompt: str, *, transcribe: bool = True, allow_remote: bool = False) -> PerceptionResult:
        record, raw = self._asset(owner_id, asset_id)
        if not record["mime_type"].startswith("audio/"):
            raise ValueError("The selected asset is not audio.")
        required = {Capability.SPEECH_TO_TEXT} if transcribe else {Capability.AUDIO_UNDERSTANDING}
        request = PerceptionRequest(owner_id, prompt, frozenset(required),
                                    (MediaPart(record["mime_type"], raw, label=record["filename"]),), "audio")
        return self.router.analyze(request, allow_remote=allow_remote)

    def analyze_video(self, owner_id: str, asset_id: str, prompt: str, *, allow_remote: bool = False) -> PerceptionResult:
        if self.video_extractor is not None:
            metadata = self.assets.get_metadata(owner_id, asset_id)
            if metadata is None:
                raise LookupError("Media asset not found.")
            if not metadata["mime_type"].startswith("video/"):
                raise ValueError("The selected asset is not a video.")

        if self.video_extractor is None:
            native_required = {
                Capability.VISION, Capability.VIDEO_UNDERSTANDING, Capability.AUDIO_UNDERSTANDING,
            }
            if not self._has_provider(native_required, allow_remote):
                raise self._missing_provider_error(native_required)
            record, raw = self._asset(owner_id, asset_id)
            if not record["mime_type"].startswith("video/"):
                raise ValueError("The selected asset is not a video.")
            # Native video-capable omni models can consume the original private
            # video bytes directly; this path does not require FFmpeg extraction.
            request = PerceptionRequest(
                owner_id, prompt,
                frozenset({Capability.VISION, Capability.VIDEO_UNDERSTANDING, Capability.AUDIO_UNDERSTANDING}),
                (MediaPart(record["mime_type"], raw, label=record["filename"]),),
                "video",
                {"native_video_input": True},
            )
            return self.router.analyze(request, allow_remote=allow_remote)

        visual_required = {Capability.VISION, Capability.VIDEO_UNDERSTANDING}
        if not self._has_provider(visual_required, allow_remote):
            raise self._missing_provider_error(visual_required)

        if callable(getattr(self.video_extractor, "extract_file", None)):
            with tempfile.TemporaryDirectory(prefix="saqlain-video-source-") as directory:
                materialized = self.assets.materialize_to_directory(owner_id, asset_id, directory)
                if materialized is None:
                    raise LookupError("Media asset not found.")
                record, source_path = materialized
                if not record["mime_type"].startswith("video/"):
                    raise ValueError("The selected asset is not a video.")
                extracted = self.video_extractor.extract_file(source_path, max_frames=MAX_VIDEO_FRAMES)
        else:
            record, raw = self._asset(owner_id, asset_id)
            if not record["mime_type"].startswith("video/"):
                raise ValueError("The selected asset is not a video.")
            extracted = self.video_extractor.extract(raw, max_frames=MAX_VIDEO_FRAMES)

        if not isinstance(extracted, ExtractedVideo):
            raise TypeError("Video extractor must return ExtractedVideo.")
        if not isinstance(extracted.warnings, tuple) or any(
            not isinstance(item, str) or len(item) > 500 for item in extracted.warnings
        ):
            raise ValueError("Video extractor warnings are invalid.")
        if (isinstance(extracted.duration_seconds, bool) or not isinstance(extracted.duration_seconds, (int, float))
                or not 0 < extracted.duration_seconds <= MAX_VIDEO_DURATION_SECONDS):
            raise ValueError("Video duration is outside the supported analysis range.")
        if not extracted.frames or len(extracted.frames) > MAX_VIDEO_FRAMES:
            raise ValueError("Video extractor returned an invalid frame count.")
        media = []
        for frame in extracted.frames:
            if not isinstance(frame, ExtractedFrame) or not frame.data or len(frame.data) > MAX_VIDEO_FRAME_BYTES:
                raise ValueError("Video extractor returned an invalid or oversized frame.")
            if frame.mime_type not in {"image/jpeg", "image/png", "image/webp"}:
                raise ValueError("Video extractor returned an unsupported frame MIME type.")
            media.append(MediaPart(frame.mime_type, frame.data, frame.timestamp_seconds, "video frame"))
        required = {Capability.VISION, Capability.VIDEO_UNDERSTANDING}
        audio_included = extracted.audio is not None
        extra_warnings = list(extracted.warnings)
        if audio_included and not self._has_provider(visual_required | {Capability.AUDIO_UNDERSTANDING}, allow_remote):
            audio_included = False
            extra_warnings.append("Audio sample was omitted because no configured provider supports audio understanding.")
        if audio_included:
            if not isinstance(extracted.audio, bytes) or not extracted.audio or len(extracted.audio) > MAX_EXTRACTED_AUDIO_BYTES:
                raise ValueError("Video extractor returned an invalid or oversized audio track.")
            if extracted.audio_mime_type not in {"audio/wav", "audio/mpeg", "audio/ogg", "audio/mp4"}:
                raise ValueError("Video extractor returned an unsupported audio MIME type.")
            media.append(MediaPart(extracted.audio_mime_type, extracted.audio, label="video audio track"))
            required.add(Capability.AUDIO_UNDERSTANDING)
        sampling_context = (
            f"Source video duration is {extracted.duration_seconds:.1f} seconds. "
            "Visual keyframes are sampled across the source at their attached timestamps."
        )
        if not audio_included:
            sampling_context += " No audio sample was provided; do not infer soundtrack details."
        elif any("sampled the first" in warning for warning in extra_warnings):
            sampling_context += " The attached audio is only an opening excerpt, not the full soundtrack."
        else:
            sampling_context += " The attached audio covers the available source audio."
        request_prompt = prompt.rstrip() + "\n\nVideo sampling context: " + sampling_context
        request = PerceptionRequest(
            owner_id, request_prompt, frozenset(required), tuple(media), "video",
            {"duration_seconds": extracted.duration_seconds, "frame_count": len(extracted.frames)},
        )
        result = self.router.analyze(request, allow_remote=allow_remote)
        if extra_warnings:
            return PerceptionResult(
                result.provider_id, result.model_id, result.text, result.transcript,
                result.structured, result.warnings + tuple(extra_warnings),
            )
        return result