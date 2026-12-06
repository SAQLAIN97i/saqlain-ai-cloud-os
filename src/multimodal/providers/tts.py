"""Local MOSS-TTS speech synthesis adapter for SGLang-Omni."""
from __future__ import annotations

import base64
import json
import struct
import wave
from dataclasses import dataclass
from collections.abc import Callable
from io import BytesIO
from urllib.error import HTTPError, URLError
from urllib.request import Request

from src.multimodal.providers.openai_compatible import (
    _local_base_url,
    _open_local,
    _validate_api_key,
)
from src.video.assets import MediaAssetStore


_MAX_TTS_RESPONSE_BYTES = 100_000_000
_MAX_TTS_TEXT_LENGTH = 12_000


@dataclass(frozen=True)
class SpeechSynthesisResult:
    provider_id: str
    model_id: str
    audio_bytes: bytes
    mime_type: str
    duration_seconds: float
    sample_rate: int
    channels: int


class MossTTSProvider:
    """Hindi-capable MOSS-TTS Local Transformer v1.5 over /v1/audio/speech.

    Reference voice assets are read by owner-scoped opaque ID and sent as a
    base64 data URI to the configured local inference server.
    """

    provider_id = "local-moss-tts"

    def __init__(
        self,
        assets: MediaAssetStore,
        model_id: str = "OpenMOSS-Team/MOSS-TTS-Local-Transformer-v1.5",
        *,
        base_url: str = "http://127.0.0.1:8000",
        api_key: str | None = "EMPTY",
        timeout_seconds: int = 900,
    ):
        if not isinstance(model_id, str) or not model_id.strip() or len(model_id) > 200:
            raise ValueError("A valid MOSS-TTS model identifier is required.")
        if not isinstance(timeout_seconds, int) or isinstance(timeout_seconds, bool) or not 1 <= timeout_seconds <= 1800:
            raise ValueError("TTS timeout must be between 1 and 1800 seconds.")
        self.assets = assets
        self.model_id = model_id.strip()
        self.base_url = _local_base_url(base_url)
        self.api_key = _validate_api_key(api_key)
        self.timeout_seconds = timeout_seconds

    @staticmethod
    def _wav_metadata(audio: bytes) -> tuple[float, int, int]:
        try:
            with wave.open(BytesIO(audio), "rb") as stream:
                rate = stream.getframerate()
                frames = stream.getnframes()
                channels = stream.getnchannels()
                if rate != 48000 or frames <= 0 or channels != 2:
                    raise ValueError
                return frames / float(rate), rate, channels
        except (wave.Error, EOFError, ValueError, struct.error) as exc:
            raise RuntimeError("MOSS-TTS must return a non-empty 48 kHz stereo WAV file.") from exc

    def synthesize(
        self,
        owner_id: str,
        text: str,
        *,
        voice: str = "default",
        language: str | None = None,
        instructions: str | None = None,
        reference_asset_id: str | None = None,
        reference_transcript: str | None = None,
    ) -> SpeechSynthesisResult:
        if not isinstance(owner_id, str) or not owner_id.strip() or len(owner_id) > 120:
            raise ValueError("A valid speech synthesis owner is required.")
        if not isinstance(text, str) or not text.strip() or len(text) > _MAX_TTS_TEXT_LENGTH:
            raise ValueError(f"Speech text must contain 1–{_MAX_TTS_TEXT_LENGTH} characters.")
        if not isinstance(voice, str) or not voice.strip() or len(voice) > 100:
            raise ValueError("A valid voice identifier is required.")
        if language is not None and (not isinstance(language, str) or not language.strip() or len(language) > 32):
            raise ValueError("Language hint must contain 1–32 characters.")
        if instructions is not None and (not isinstance(instructions, str) or len(instructions) > 2000):
            raise ValueError("Speech instructions must be at most 2000 characters.")
        if (reference_asset_id is None) != (reference_transcript is None):
            raise ValueError("Voice cloning requires both a reference asset and its transcript.")
        if reference_transcript is not None and (
            not isinstance(reference_transcript, str) or not reference_transcript.strip()
            or len(reference_transcript) > 8000
        ):
            raise ValueError("Reference transcript must contain 1–8000 characters.")

        payload = {
            "model": self.model_id,
            "voice": voice.strip(),
            "input": text,
        }
        if language:
            payload["language"] = language.strip()
        if instructions:
            payload["instructions"] = instructions
        if reference_asset_id is not None:
            found = self.assets.read_bytes(owner_id, reference_asset_id)
            if found is None:
                raise LookupError("Voice reference asset not found.")
            record, raw = found
            if not record["mime_type"].startswith("audio/"):
                raise ValueError("Voice reference asset must contain audio.")
            data = base64.b64encode(raw).decode("ascii")
            payload["ref_audio"] = f"data:{record['mime_type']};base64,{data}"
            payload["ref_text"] = reference_transcript

        headers = {"Content-Type": "application/json", "Accept": "audio/wav"}
        if self.api_key:
            headers["Authorization"] = "Bearer " + self.api_key
        request = Request(
            self.base_url + "/v1/audio/speech",
            data=json.dumps(payload, separators=(",", ":")).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with _open_local(request, timeout=self.timeout_seconds) as response:
                audio = response.read(_MAX_TTS_RESPONSE_BYTES + 1)
        except (HTTPError, URLError, TimeoutError, OSError) as exc:
            raise RuntimeError("Local MOSS-TTS inference request failed.") from exc
        if len(audio) > _MAX_TTS_RESPONSE_BYTES:
            raise RuntimeError("MOSS-TTS returned an oversized audio response.")
        duration, sample_rate, channels = self._wav_metadata(audio)
        return SpeechSynthesisResult(
            self.provider_id, self.model_id, audio, "audio/wav",
            duration, sample_rate, channels,
        )


class MossTTSRendererAdapter:
    """Adapt MOSS-TTS to the existing FFmpegRenderer narration interface.

    Named scene voice profiles are deployment-mapped to private reference audio
    asset IDs and transcripts. Speech speed is applied by FFmpegRenderer after
    synthesis, avoiding unsupported speed fields on the model server.
    """

    handles_speed = False
    supports_scene_metadata = True
    _LANGUAGE_NAMES = {
        "hi": "Hindi", "en": "English", "ur": "Urdu", "mr": "Marathi",
        "ar": "Arabic", "cs": "Czech", "da": "Danish", "nl": "Dutch",
        "fi": "Finnish", "fr": "French", "de": "German", "el": "Greek",
        "he": "Hebrew", "hu": "Hungarian", "it": "Italian", "ja": "Japanese",
        "ko": "Korean", "mk": "Macedonian", "ms": "Malay", "fa": "Persian",
        "pl": "Polish", "pt": "Portuguese", "ro": "Romanian", "ru": "Russian",
        "es": "Spanish", "sw": "Swahili", "sv": "Swedish", "tl": "Tagalog",
        "th": "Thai", "tr": "Turkish", "vi": "Vietnamese", "yue": "Cantonese",
    }

    supports_owner_context = True

    def __init__(self, provider: MossTTSProvider, owner_id: str | None = None, *,
                 voice_profiles: dict[str, dict] | Callable[[str], dict[str, dict]] | None = None,
                 default_language: str | None = None):
        if owner_id is not None and (
            not isinstance(owner_id, str) or not owner_id.strip() or len(owner_id) > 120
        ):
            raise ValueError("A valid renderer owner is required.")
        is_voice_library = (
            voice_profiles is not None
            and callable(getattr(voice_profiles, "get", None))
            and callable(getattr(voice_profiles, "list_profiles", None))
        )
        if voice_profiles is not None and not isinstance(voice_profiles, dict) and not callable(voice_profiles) and not is_voice_library:
            raise ValueError("Voice profiles must be a mapping, owner resolver, or VoiceLibraryStore.")
        if isinstance(voice_profiles, dict) and len(voice_profiles) > 100:
            raise ValueError("At most 100 MOSS voice profiles may be mapped.")
        if default_language is not None and (
            not isinstance(default_language, str) or not default_language.strip() or len(default_language) > 32
        ):
            raise ValueError("Default TTS language must contain 1–32 characters.")
        self.provider = provider
        self.owner_id = owner_id.strip() if owner_id else None
        self.voice_profiles = voice_profiles or {}
        self.default_language = default_language

    def synthesize(self, text: str, *, voice: str | None = None, speed: float = 1.0,
                   language: str | None = None, instructions: str | None = None,
                   owner_id: str | None = None) -> dict:
        if not isinstance(speed, (int, float)) or isinstance(speed, bool) or not 0.25 <= speed <= 4.0:
            raise ValueError("Speech speed must be between 0.25 and 4.0.")
        effective_owner = self.owner_id or owner_id
        if not isinstance(effective_owner, str) or not effective_owner.strip() or len(effective_owner) > 120:
            raise ValueError("A trusted owner context is required for MOSS-TTS synthesis.")
        if self.owner_id is not None and owner_id is not None and owner_id != self.owner_id:
            raise ValueError("MOSS-TTS renderer owner does not match the render project owner.")
        if callable(getattr(self.voice_profiles, "list_profiles", None)):
            profile = self.voice_profiles.get(effective_owner, voice) if voice and voice != "default" else {}
        else:
            profiles = self.voice_profiles(effective_owner) if callable(self.voice_profiles) else self.voice_profiles
            if not isinstance(profiles, dict) or len(profiles) > 100:
                raise ValueError("Owner voice profile resolver returned an invalid mapping.")
            profile = profiles.get(voice) if voice and voice != "default" else {}
        if voice and voice != "default" and not isinstance(profile, dict):
            raise LookupError("The selected scene voice profile is not mapped to a MOSS reference voice.")
        if not isinstance(profile, dict):
            profile = {}
        selected_language = profile.get("language") or language or self.default_language
        if selected_language:
            selected_language = self._LANGUAGE_NAMES.get(selected_language.lower().split("-", 1)[0], selected_language)
        selected_instructions = profile.get("instructions") or instructions
        result = self.provider.synthesize(
            effective_owner,
            text,
            voice=profile.get("voice", "default"),
            language=selected_language,
            instructions=selected_instructions,
            reference_asset_id=profile.get("reference_asset_id"),
            reference_transcript=profile.get("reference_transcript"),
        )
        return {
            "audio_bytes": result.audio_bytes,
            "mime_type": result.mime_type,
            "duration_seconds": result.duration_seconds,
        }
