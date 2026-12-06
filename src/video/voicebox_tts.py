"""Voicebox local REST API client for scene narration audio.

The client talks only to a configured Voicebox endpoint. It never downloads
models, accepts arbitrary request headers, or exposes credentials in project data.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request
import wave
from io import BytesIO
from typing import Any


class VoiceboxTTS:
    """Generate one WAV narration clip through Voicebox's OpenAI-compatible API."""

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:17493",
        model: str = "tts-1",
        voice: str = "default",
        timeout: float = 180.0,
    ):
        if not isinstance(base_url, str) or not base_url.startswith(("http://", "https://")):
            raise ValueError("Voicebox base URL must be an HTTP(S) URL.")
        if not isinstance(model, str) or not model.strip() or len(model) > 100:
            raise ValueError("A valid Voicebox TTS model is required.")
        if not isinstance(voice, str) or not voice.strip() or len(voice) > 100:
            raise ValueError("A valid Voicebox voice profile is required.")
        if not isinstance(timeout, (int, float)) or timeout <= 0:
            raise ValueError("Voicebox timeout must be positive.")
        self.base_url = base_url.rstrip("/")
        self.model = model.strip()
        self.voice = voice.strip()
        self.timeout = float(timeout)

    @staticmethod
    def wav_duration(audio: bytes) -> float:
        try:
            with wave.open(BytesIO(audio), "rb") as stream:
                rate = stream.getframerate()
                frames = stream.getnframes()
                if rate <= 0 or frames <= 0:
                    raise ValueError
                return frames / float(rate)
        except (wave.Error, EOFError, ValueError) as exc:
            raise ValueError("Voicebox must return a valid, non-empty WAV audio response.") from exc

    def synthesize(self, text: str, *, voice: str | None = None, speed: float = 1.0) -> dict[str, Any]:
        if not isinstance(text, str) or not text.strip() or len(text) > 4000:
            raise ValueError("Narration text must contain 1–4000 characters.")
        selected_voice = self.voice if voice is None else voice
        if not isinstance(selected_voice, str) or not selected_voice.strip() or len(selected_voice) > 100:
            raise ValueError("A valid Voicebox voice profile is required.")
        if not isinstance(speed, (int, float)) or isinstance(speed, bool) or not 0.25 <= speed <= 4.0:
            raise ValueError("Speech speed must be between 0.25 and 4.0.")
        payload = json.dumps({
            "model": self.model,
            "voice": selected_voice.strip(),
            "input": text,
            "speed": float(speed),
            "response_format": "wav",
        }).encode("utf-8")
        request = urllib.request.Request(
            self.base_url + "/v1/audio/speech",
            data=payload,
            headers={"Content-Type": "application/json", "Accept": "audio/wav"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                audio = response.read()
        except urllib.error.HTTPError as exc:
            detail = exc.read(1000).decode("utf-8", "replace")
            raise RuntimeError(f"Voicebox TTS request failed ({exc.code}): {detail}") from exc
        except (urllib.error.URLError, TimeoutError) as exc:
            raise RuntimeError("Voicebox TTS service is unreachable or timed out.") from exc
        duration = self.wav_duration(audio)
        return {"audio_bytes": audio, "mime_type": "audio/wav", "duration_seconds": duration}
