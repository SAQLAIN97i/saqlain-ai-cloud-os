"""Voicebox local REST API client for scene narration audio and voice discovery.

The client talks only to a configured Voicebox endpoint. It never downloads
models, accepts arbitrary request headers, or exposes credentials in project data.
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
import wave
from io import BytesIO
from typing import Any


class VoiceboxTTS:
    """Generate WAV narration and discover saved/preset voices through Voicebox."""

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
        if not isinstance(timeout, (int, float)) or isinstance(timeout, bool) or timeout <= 0:
            raise ValueError("Voicebox timeout must be positive.")
        self.base_url = base_url.rstrip("/")
        self.model = model.strip()
        self.voice = voice.strip()
        self.timeout = float(timeout)

    def _request(self, path: str, *, payload: dict[str, Any] | None = None,
                 accept: str = "application/json") -> bytes:
        data = None if payload is None else json.dumps(payload).encode("utf-8")
        headers = {"Accept": accept}
        if data is not None:
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(
            self.base_url + path, data=data, headers=headers,
            method="GET" if data is None else "POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                return response.read()
        except urllib.error.HTTPError as exc:
            detail = exc.read(1000).decode("utf-8", "replace")
            raise RuntimeError(f"Voicebox request failed ({exc.code}): {detail}") from exc
        except (urllib.error.URLError, TimeoutError) as exc:
            raise RuntimeError("Voicebox service is unreachable or timed out.") from exc

    def list_profiles(self) -> list[dict[str, Any]]:
        """Return saved Voicebox profiles, including their stable profile IDs."""
        try:
            payload = json.loads(self._request("/profiles"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise RuntimeError("Voicebox returned invalid JSON for its profile list.") from exc
        if not isinstance(payload, list):
            raise RuntimeError("Voicebox profile list has an unexpected response shape.")
        profiles = []
        for item in payload:
            if not isinstance(item, dict):
                continue
            profile_id, name = item.get("id"), item.get("name")
            if not isinstance(profile_id, str) or not profile_id or not isinstance(name, str) or not name:
                continue
            profiles.append({
                "id": profile_id,
                "name": name,
                "language": item.get("language"),
                "voice_type": item.get("voice_type"),
                "preset_engine": item.get("preset_engine"),
                "preset_voice_id": item.get("preset_voice_id"),
                "default_engine": item.get("default_engine"),
                "default_model_size": item.get("default_model_size"),
                "selection_value": name,
                "source": "profile",
            })
        return profiles

    def list_preset_voices(self, engine: str) -> list[dict[str, Any]]:
        """Return built-in preset voices for a Voicebox engine."""
        if not isinstance(engine, str) or not re.fullmatch(r"[a-z0-9_]{1,50}", engine):
            raise ValueError("A valid Voicebox engine identifier is required.")
        try:
            payload = json.loads(self._request(f"/profiles/presets/{engine}"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise RuntimeError("Voicebox returned invalid JSON for its preset voice list.") from exc
        if not isinstance(payload, dict) or not isinstance(payload.get("voices"), list):
            raise RuntimeError("Voicebox preset voice list has an unexpected response shape.")
        voices = []
        for item in payload["voices"]:
            if not isinstance(item, dict):
                continue
            voice_id, name = item.get("voice_id"), item.get("name")
            if not isinstance(voice_id, str) or not voice_id or not isinstance(name, str) or not name:
                continue
            voices.append({
                "id": voice_id,
                "name": name,
                "gender": item.get("gender"),
                "language": item.get("language"),
                "selection_value": voice_id,
                "engine": engine,
                "source": "preset",
            })
        return voices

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
