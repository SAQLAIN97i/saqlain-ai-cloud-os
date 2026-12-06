"""Typed, bounded contracts for image, audio and video understanding."""
from __future__ import annotations
from dataclasses import dataclass, field
from enum import Enum
import math
from typing import Any

class Capability(str, Enum):
    VISION = "vision"
    SPEECH_TO_TEXT = "speech_to_text"
    AUDIO_UNDERSTANDING = "audio_understanding"
    VIDEO_UNDERSTANDING = "video_understanding"
    MULTIMODAL_REASONING = "multimodal_reasoning"

@dataclass(frozen=True)
class MediaPart:
    mime_type: str
    data: bytes = field(repr=False)
    timestamp_seconds: float | None = None
    label: str | None = None
    def __post_init__(self):
        if not isinstance(self.mime_type, str) or not self.mime_type:
            raise ValueError("A media MIME type is required.")
        if not isinstance(self.data, bytes) or not self.data:
            raise ValueError("Media content must be non-empty bytes.")
        if self.timestamp_seconds is not None and (isinstance(self.timestamp_seconds, bool) or not isinstance(self.timestamp_seconds, (int, float)) or not math.isfinite(self.timestamp_seconds) or self.timestamp_seconds < 0):
            raise ValueError("Media timestamps must be non-negative numbers.")
        if self.label is not None and (not isinstance(self.label, str) or len(self.label) > 120):
            raise ValueError("Media labels must be at most 120 characters.")

@dataclass(frozen=True)
class PerceptionRequest:
    owner_id: str
    prompt: str
    required_capabilities: frozenset[Capability]
    media: tuple[MediaPart, ...]
    task_kind: str
    metadata: dict[str, Any] = field(default_factory=dict)
    def __post_init__(self):
        if not isinstance(self.owner_id, str) or not self.owner_id.strip() or len(self.owner_id) > 120:
            raise ValueError("A valid owner is required.")
        if not isinstance(self.prompt, str) or len(self.prompt) > 8000:
            raise ValueError("Prompt must be a string of at most 8000 characters.")
        if not self.required_capabilities or not all(isinstance(c, Capability) for c in self.required_capabilities):
            raise ValueError("Valid model capabilities are required.")
        if not self.media or len(self.media) > 128:
            raise ValueError("A request must contain 1–128 media parts.")
        if self.task_kind not in {"image", "audio", "video"}:
            raise ValueError("Unsupported perception task kind.")

@dataclass(frozen=True)
class PerceptionResult:
    provider_id: str
    model_id: str
    text: str
    transcript: str | None = None
    structured: dict[str, Any] = field(default_factory=dict)
    warnings: tuple[str, ...] = ()
    def __post_init__(self):
        if not self.provider_id or not self.model_id:
            raise ValueError("Provider and model identifiers are required.")
        if not isinstance(self.text, str) or len(self.text) > 100_000:
            raise ValueError("Provider response text is invalid or too large.")
        if self.transcript is not None and (not isinstance(self.transcript, str) or len(self.transcript) > 100_000):
            raise ValueError("Provider transcript is invalid or too large.")
