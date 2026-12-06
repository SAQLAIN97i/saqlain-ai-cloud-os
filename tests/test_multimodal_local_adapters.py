import base64
import json
import tempfile
import unittest
import wave
from io import BytesIO
from pathlib import Path
from urllib.request import Request
from unittest.mock import patch

from src.multimodal.models import Capability, MediaPart, PerceptionRequest
from src.multimodal.pipeline import PerceptionService
from src.multimodal.providers.tts import MossTTSProvider, MossTTSRendererAdapter
from src.multimodal.voice_library import VoiceLibraryStore
from src.multimodal.router import ProviderRegistration, ProviderRouter
from src.video.assets import MediaAssetStore
from src.multimodal.providers.openai_compatible import (
    OpenAICompatibleASRProvider,
    OpenAICompatibleOmniProvider,
    OpenAICompatibleVisionProvider,
    _NoRedirect,
    _open_local,
)

class FakeResponse:
    def __init__(self, payload): self.payload = payload
    def __enter__(self): return self
    def __exit__(self, *args): return False
    def read(self, size=-1): return self.payload[:size]

class LocalAdapterTests(unittest.TestCase):
    def test_vision_posts_image_as_data_uri_to_local_model(self):
        provider = OpenAICompatibleVisionProvider("molmo2-local")
        request = PerceptionRequest("owner:a", "Read the sign", frozenset({Capability.VISION}),
                                    (MediaPart("image/png", b"pngbytes"),), "image")
        payload = {"choices": [{"message": {"content": "A stop sign."}}]}
        with patch("src.multimodal.providers.openai_compatible._open_local", return_value=FakeResponse(json.dumps(payload).encode())) as mocked:
            result = provider.analyze(request)
        self.assertEqual(result.text, "A stop sign.")
        sent = json.loads(mocked.call_args.args[0].data.decode())
        self.assertEqual(sent["model"], "molmo2-local")
        self.assertIn("data:image/png;base64,", sent["messages"][0]["content"][1]["image_url"]["url"])
        self.assertTrue(mocked.call_args.args[0].full_url.startswith("http://127.0.0.1:8000/"))

    def test_asr_sends_multipart_audio_and_returns_transcript(self):
        provider = OpenAICompatibleASRProvider("qwen3-asr-0.6b")
        request = PerceptionRequest("owner:a", "Transcribe Hindi speech", frozenset({Capability.SPEECH_TO_TEXT}),
                                    (MediaPart("audio/wav", b"RIFF....WAVE"),), "audio")
        with patch("src.multimodal.providers.openai_compatible._open_local", return_value=FakeResponse(b'{"text":"Namaste"}')) as mocked:
            result = provider.analyze(request)
        self.assertEqual(result.transcript, "Namaste")
        req = mocked.call_args.args[0]
        self.assertIn(b"multipart/form-data", req.get_header("Content-type").encode())
        self.assertIn(b"qwen3-asr-0.6b", req.data)
        self.assertIn(b"RIFF....WAVE", req.data)


    def test_perception_service_routes_transcription_to_asr_only(self):
        with tempfile.TemporaryDirectory() as temp:
            store = MediaAssetStore(Path(temp) / "assets")
            asset = store.save_base64("owner:a", "voice.wav", "audio/wav",
                                      base64.b64encode(b"RIFF....WAVE").decode())
            provider = OpenAICompatibleASRProvider("qwen3-asr-0.6b")
            service = PerceptionService(store, ProviderRouter([ProviderRegistration(provider)]))
            with patch("src.multimodal.providers.openai_compatible._open_local",
                       return_value=FakeResponse(b'{"text":"Namaste"}')):
                result = service.analyze_audio("owner:a", asset["id"], "Transcribe", transcribe=True)
            self.assertEqual(result.transcript, "Namaste")


    def test_qwen_omni_sends_native_video_to_local_server(self):
        provider = OpenAICompatibleOmniProvider()
        request = PerceptionRequest(
            "owner:a", "Describe the events and sounds",
            frozenset({Capability.VISION, Capability.VIDEO_UNDERSTANDING, Capability.AUDIO_UNDERSTANDING}),
            (MediaPart("video/mp4", b"fake-mp4"),), "video",
        )
        payload = {"choices": [{"message": {"content": "A person walks across the room."}}]}
        with patch("src.multimodal.providers.openai_compatible._open_local",
                   return_value=FakeResponse(json.dumps(payload).encode())) as mocked:
            result = provider.analyze(request)
        self.assertIn("walks", result.text)
        sent = json.loads(mocked.call_args.args[0].data.decode())
        self.assertEqual(sent["modalities"], ["text"])
        self.assertEqual(len(sent["sampling_params_list"]), 3)
        self.assertEqual(sent["messages"][0]["content"][0]["type"], "video_url")
        self.assertTrue(sent["mm_processor_kwargs"]["use_audio_in_video"])
        self.assertTrue(sent["messages"][0]["content"][0]["video_url"]["url"].startswith("data:video/mp4;base64,"))




    @staticmethod
    def make_wav():
        buffer = BytesIO()
        with wave.open(buffer, "wb") as stream:
            stream.setnchannels(2)
            stream.setsampwidth(2)
            stream.setframerate(48000)
            stream.writeframes(b"\x00\x00\x00\x00" * 4800)
        return buffer.getvalue()

    def test_moss_tts_generates_hindi_wav_and_uses_owner_scoped_voice_reference(self):
        with tempfile.TemporaryDirectory() as temp:
            store = MediaAssetStore(Path(temp) / "assets")
            reference = store.save_base64(
                "owner:a", "voice.wav", "audio/wav",
                base64.b64encode(self.make_wav()).decode(),
            )
            provider = MossTTSProvider(store)
            with patch("src.multimodal.providers.tts._open_local",
                       return_value=FakeResponse(self.make_wav())) as mocked:
                result = provider.synthesize(
                    "owner:a", "Namaste, kaise hain?", voice="default",
                    language="Hindi", instructions="Warm documentary narration",
                    reference_asset_id=reference["id"], reference_transcript="Hello there.",
                )
            self.assertEqual(result.mime_type, "audio/wav")
            self.assertAlmostEqual(result.duration_seconds, 0.1, places=2)
            self.assertEqual(result.sample_rate, 48000)
            self.assertEqual(result.channels, 2)
            payload = json.loads(mocked.call_args.args[0].data.decode())
            self.assertEqual(payload["language"], "Hindi")
            self.assertEqual(payload["ref_text"], "Hello there.")
            self.assertTrue(payload["ref_audio"].startswith("data:audio/wav;base64,"))


    def test_moss_tts_renderer_adapter_returns_renderer_contract(self):
        with tempfile.TemporaryDirectory() as temp:
            store = MediaAssetStore(Path(temp) / "assets")
            provider = MossTTSProvider(store)
            adapter = MossTTSRendererAdapter(provider, "owner:a", default_language="Hindi")
            with patch("src.multimodal.providers.tts._open_local",
                       return_value=FakeResponse(self.make_wav())):
                result = adapter.synthesize("Namaste")
            self.assertEqual(result["mime_type"], "audio/wav")
            self.assertAlmostEqual(result["duration_seconds"], 0.1, places=2)

    def test_moss_tts_renderer_adapter_rejects_unmapped_voice_but_accepts_ffmpeg_speed(self):
        with tempfile.TemporaryDirectory() as temp:
            provider = MossTTSProvider(MediaAssetStore(Path(temp) / "assets"))
            adapter = MossTTSRendererAdapter(provider, "owner:a")
            with self.assertRaises(LookupError):
                adapter.synthesize("Hello", voice="unmapped")
            with patch("src.multimodal.providers.tts._open_local",
                       return_value=FakeResponse(self.make_wav())):
                generated = adapter.synthesize("Hello", speed=1.25)
            self.assertEqual(generated["mime_type"], "audio/wav")

    def test_moss_renderer_requires_trusted_owner_and_scopes_voice_assets(self):
        with tempfile.TemporaryDirectory() as temp:
            store = MediaAssetStore(Path(temp) / "assets")
            reference = store.save_base64(
                "owner:a", "voice.wav", "audio/wav",
                base64.b64encode(self.make_wav()).decode(),
            )
            adapter = MossTTSRendererAdapter(
                MossTTSProvider(store), None,
                voice_profiles={"asha": {
                    "reference_asset_id": reference["id"],
                    "reference_transcript": "Hello there.",
                }},
            )
            with self.assertRaises(ValueError):
                adapter.synthesize("Hello", voice="asha")
            with self.assertRaises(LookupError):
                adapter.synthesize("Hello", voice="asha", owner_id="owner:b")
            with patch("src.multimodal.providers.tts._open_local",
                       return_value=FakeResponse(self.make_wav())):
                result = adapter.synthesize("Hello", voice="asha", owner_id="owner:a")
            self.assertEqual(result["mime_type"], "audio/wav")

    def test_moss_renderer_resolves_persistent_voice_library_profile_ids(self):
        with tempfile.TemporaryDirectory() as temp:
            assets = MediaAssetStore(Path(temp) / "assets")
            reference = assets.save_base64(
                "owner:a", "reference.wav", "audio/wav",
                base64.b64encode(self.make_wav()).decode(),
            )
            library = VoiceLibraryStore(Path(temp) / "voices.json", assets)
            profile = library.create(
                "owner:a", "Narrator", reference["id"], "Hello there.",
                language="hi-IN", instructions="Warm storyteller", voice="default",
            )
            adapter = MossTTSRendererAdapter(
                MossTTSProvider(assets), None, voice_profiles=library,
            )
            with self.assertRaises(LookupError):
                adapter.synthesize("Namaste", voice=profile["id"], owner_id="owner:b")
            with patch("src.multimodal.providers.tts._open_local",
                       return_value=FakeResponse(self.make_wav())) as mocked:
                result = adapter.synthesize(
                    "Namaste dosto", voice=profile["id"], owner_id="owner:a",
                )
            payload = json.loads(mocked.call_args.args[0].data.decode())
            self.assertEqual(payload["language"], "Hindi")
            self.assertEqual(payload["instructions"], "Warm storyteller")
            self.assertEqual(payload["ref_text"], "Hello there.")
            self.assertTrue(payload["ref_audio"].startswith("data:audio/wav;base64,"))
            self.assertEqual(result["mime_type"], "audio/wav")

    def test_moss_tts_rejects_voice_reference_from_another_owner(self):
        with tempfile.TemporaryDirectory() as temp:
            store = MediaAssetStore(Path(temp) / "assets")
            reference = store.save_base64(
                "owner:a", "voice.wav", "audio/wav",
                base64.b64encode(self.make_wav()).decode(),
            )
            provider = MossTTSProvider(store)
            with self.assertRaises(LookupError):
                provider.synthesize(
                    "owner:b", "Hello", reference_asset_id=reference["id"],
                    reference_transcript="Hello",
                )

    def test_qwen_omni_audio_event_understanding_adapter(self):
        provider = OpenAICompatibleOmniProvider()
        request = PerceptionRequest(
            "owner:a", "Describe the sounds",
            frozenset({Capability.AUDIO_UNDERSTANDING}),
            (MediaPart("audio/wav", b"RIFF....WAVE"),), "audio",
        )
        payload = {"choices": [{"message": {"content": "A dog is barking."}}]}
        with patch("src.multimodal.providers.openai_compatible._open_local",
                   return_value=FakeResponse(json.dumps(payload).encode())) as mocked:
            result = provider.analyze(request)
        self.assertIn("dog", result.text)
        sent = json.loads(mocked.call_args.args[0].data.decode())
        self.assertEqual(sent["messages"][0]["content"][0]["type"], "audio_url")

    def test_local_http_client_disables_redirects(self):
        with patch("src.multimodal.providers.openai_compatible.build_opener") as build:
            build.return_value.open.return_value = FakeResponse(b"ok")
            with _open_local(Request("http://127.0.0.1:8000/v1"), timeout=3):
                pass
        handlers = build.call_args.args
        self.assertTrue(any(handler is _NoRedirect or isinstance(handler, _NoRedirect) for handler in handlers))
        self.assertTrue(any(type(handler).__name__ == "ProxyHandler" for handler in handlers))

    def test_remote_endpoint_rejected_by_default(self):
        for url in ("https://example.com/v1", "http://192.168.1.10:8000/v1", "http://evil.example:8000/v1", "http://localhost:8000/v1"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                OpenAICompatibleVisionProvider("model", base_url=url)



    def test_media_timestamp_must_be_finite(self):
        for value in (float("nan"), float("inf"), float("-inf")):
            with self.subTest(value=value), self.assertRaises(ValueError):
                MediaPart("image/jpeg", b"jpeg", timestamp_seconds=value)

    def test_credentials_reject_header_injection(self):
        with self.assertRaises(ValueError):
            OpenAICompatibleASRProvider("qwen3-asr", api_key="bad" + chr(10) + "header")

    def test_vision_adapter_rejects_non_vision_capabilities(self):
        provider = OpenAICompatibleVisionProvider("model")
        request = PerceptionRequest("owner:a", "Analyse video",
                                    frozenset({Capability.VISION, Capability.VIDEO_UNDERSTANDING}),
                                    (MediaPart("image/jpeg", b"jpeg"),), "video")
        with self.assertRaises(ValueError): provider.analyze(request)

if __name__ == "__main__": unittest.main()
