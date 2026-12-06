import base64
import io
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path
from src.multimodal.models import Capability, PerceptionResult
from src.multimodal.pipeline import ExtractedFrame, ExtractedVideo, PerceptionService
from src.multimodal.router import ProviderRegistration, ProviderRouter
from src.video.assets import MediaAssetStore

class FakeProvider:
    provider_id = "fake-local"
    model_id = "fake-multimodal"
    capabilities = frozenset(Capability)
    def __init__(self): self.requests = []
    def analyze(self, request):
        self.requests.append(request)
        return PerceptionResult(self.provider_id, self.model_id, "analysed", transcript="spoken words")

class FakeVideoExtractor:
    def extract(self, video_bytes, *, max_frames):
        return ExtractedVideo(12.5, (ExtractedFrame(0.0, b"frame-1"), ExtractedFrame(4.0, b"frame-2")), b"audio-track")

class MultimodalTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.assets = MediaAssetStore(Path(self.temp.name) / "assets")
        self.provider = FakeProvider()
        self.router = ProviderRouter([ProviderRegistration(self.provider, "local", 1)])
        self.service = PerceptionService(self.assets, self.router, FakeVideoExtractor())
    def tearDown(self): self.temp.cleanup()
    def save(self, name, mime, raw):
        return self.assets.save_base64("user:a", name, mime, base64.b64encode(raw).decode())["id"]
    def test_image_routes_to_vision_provider(self):
        asset_id = self.save("photo.png", "image/png", b"\x89PNG\r\n\x1a\nimage")
        result = self.service.analyze_image("user:a", asset_id, "Describe it")
        self.assertEqual(result.text, "analysed")
        self.assertEqual(self.provider.requests[-1].required_capabilities, {Capability.VISION})
    def test_audio_transcription_requires_asr(self):
        asset_id = self.save("voice.wav", "audio/wav", b"RIFF0000WAVEaudio")
        self.service.analyze_audio("user:a", asset_id, "What is said?")
        self.assertEqual(self.provider.requests[-1].required_capabilities, {Capability.SPEECH_TO_TEXT})
    def test_video_combines_timestamped_frames_and_audio(self):
        asset_id = self.save("clip.mp4", "video/mp4", b"0000ftypisomvideo")
        self.service.analyze_video("user:a", asset_id, "Summarize")
        request = self.provider.requests[-1]
        self.assertEqual(request.task_kind, "video")
        self.assertEqual(len(request.media), 3)
        self.assertIn(Capability.VIDEO_UNDERSTANDING, request.required_capabilities)
        self.assertIn(Capability.AUDIO_UNDERSTANDING, request.required_capabilities)
        self.assertEqual(request.media[1].timestamp_seconds, 4.0)
    def test_file_based_video_sampler_avoids_loading_original_video_into_memory(self):
        raw = b"\x00\x00\x00\x18ftypisom" + b"v" * 5_100_000
        asset = self.assets.save_stream(
            "user:a", "long-video.mp4", "video/mp4",
            io.BytesIO(raw), content_length=len(raw),
        )

        class FileOnlyExtractor:
            def __init__(self):
                self.observed_size = 0
            def extract_file(self, source_path, *, max_frames):
                path = Path(source_path)
                self.observed_size = path.stat().st_size
                self.asserted_private_path = path.parent.name.startswith("saqlain-video-source-")
                return ExtractedVideo(
                    3600.0,
                    (ExtractedFrame(180.0, bytes([255, 216, 255]) + b"frame"),),
                    b"RIFF0000WAVEaudio",
                    "audio/wav",
                    ("Audio understanding sampled the first 30 seconds only.",),
                )

        extractor = FileOnlyExtractor()
        service = PerceptionService(self.assets, self.router, extractor)
        with patch.object(self.assets, "read_bytes", side_effect=AssertionError("full source must not be buffered")):
            result = service.analyze_video("user:a", asset["id"], "Summarize the full video")
        self.assertEqual(extractor.observed_size, len(raw))
        self.assertTrue(extractor.asserted_private_path)
        self.assertIn("first 30 seconds", result.warnings[-1])
        request = self.provider.requests[-1]
        self.assertEqual(request.task_kind, "video")
        self.assertIn("opening excerpt", request.prompt)
        self.assertEqual(len(request.media), 2)
        self.assertIn(Capability.AUDIO_UNDERSTANDING, request.required_capabilities)

    def test_video_pipeline_omits_audio_when_provider_does_not_support_it(self):
        class VisualProvider:
            provider_id = "visual-only"
            model_id = "vision-video-test"
            capabilities = frozenset({Capability.VISION, Capability.VIDEO_UNDERSTANDING})
            def __init__(self):
                self.requests = []
            def analyze(self, request):
                self.requests.append(request)
                return PerceptionResult(self.provider_id, self.model_id, "Visual events described.")

        class FileExtractor:
            def extract_file(self, source_path, *, max_frames):
                return ExtractedVideo(
                    20.0, (ExtractedFrame(10.0, bytes([255, 216, 255]) + b"frame"),),
                    b"RIFF0000WAVEaudio", "audio/wav",
                )

        raw = b"\\x00\\x00\\x00\\x18ftypisom" + b"video"
        asset = self.assets.save_base64(
            "user:a", "clip.mp4", "video/mp4", base64.b64encode(raw).decode(),
        )
        provider = VisualProvider()
        service = PerceptionService(
            self.assets, ProviderRouter([ProviderRegistration(provider)]), FileExtractor(),
        )
        result = service.analyze_video("user:a", asset["id"], "Describe the events")
        request = provider.requests[0]
        self.assertEqual(len(request.media), 1)
        self.assertNotIn(Capability.AUDIO_UNDERSTANDING, request.required_capabilities)
        self.assertIn("No audio sample was provided", request.prompt)
        self.assertTrue(any("no configured provider supports audio" in warning for warning in result.warnings))

    def test_owner_isolation(self):
        asset_id = self.save("photo.png", "image/png", b"\x89PNG\r\n\x1a\nimage")
        with self.assertRaises(LookupError): self.service.analyze_image("user:b", asset_id, "Describe")
    def test_remote_provider_requires_explicit_consent(self):
        remote = FakeProvider()
        remote.provider_id = "remote"
        router = ProviderRouter([ProviderRegistration(remote, "remote", 1)])
        image_id = self.save("photo.png", "image/png", b"\x89PNG\r\n\x1a\nimage")
        service = PerceptionService(self.assets, router)
        with self.assertRaises(RuntimeError): service.analyze_image("user:a", image_id, "Describe")
        service.analyze_image("user:a", image_id, "Describe", allow_remote=True)

    def test_native_video_can_route_without_ffmpeg_decoder(self):
        video_id = self.save("clip.mp4", "video/mp4", b"0000ftypisomvideo")
        service = PerceptionService(self.assets, self.router)
        result = service.analyze_video("user:a", video_id, "Summarize this clip")
        self.assertEqual(result.text, "analysed")
        self.assertEqual(self.provider.requests[-1].media[0].mime_type, "video/mp4")
        self.assertTrue(self.provider.requests[-1].metadata["native_video_input"])

    def test_no_fake_provider_or_video_runtime_claimed(self):
        image_id = self.save("photo.png", "image/png", b"\x89PNG\r\n\x1a\nimage")
        with self.assertRaises(RuntimeError): PerceptionService(self.assets, ProviderRouter()).analyze_image("user:a", image_id, "Describe")
        video_id = self.save("clip.mp4", "video/mp4", b"0000ftypisomvideo")
        with self.assertRaises(RuntimeError): PerceptionService(self.assets, ProviderRouter()).analyze_video("user:a", video_id, "Summarize")

if __name__ == "__main__": unittest.main()
