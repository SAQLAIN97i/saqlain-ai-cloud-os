import base64
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.multimodal.models import Capability, PerceptionResult
from src.multimodal.pipeline import PerceptionService
from src.multimodal.router import ProviderRegistration, ProviderRouter
from src.tasks import mcp_server
from src.video.assets import MediaAssetStore

class FakeProvider:
    provider_id = "test-local-omni"
    model_id = "test-model"
    capabilities = frozenset(Capability)
    def analyze(self, request):
        return PerceptionResult(self.provider_id, self.model_id, "understood", transcript="hello there")

class MultimodalMCPTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.assets = MediaAssetStore(Path(self.temp.name) / "assets")
        self.image_id = self.save("image.png", "image/png", b"\\x89PNG\\r\\n\\x1a\\nimage")
        self.audio_id = self.save("speech.wav", "audio/wav", b"RIFF0000WAVEaudio")
        self.video_id = self.save("clip.mp4", "video/mp4", b"0000ftypisomvideo")
        self.service = PerceptionService(
            self.assets,
            ProviderRouter([ProviderRegistration(FakeProvider(), "local", 1)]),
        )
        self.actor_patch = patch.object(mcp_server, "_actor_id", return_value="owner:a")
        self.service_patch = patch.object(mcp_server, "_perception_service", return_value=self.service)
        self.actor_patch.start()
        self.service_patch.start()

    def tearDown(self):
        self.actor_patch.stop()
        self.service_patch.stop()
        self.temp.cleanup()

    def save(self, filename, mime, raw):
        return self.assets.save_base64("owner:a", filename, mime, base64.b64encode(raw).decode())["id"]

    def test_provider_list_and_image_analysis(self):
        providers = json.loads(mcp_server.list_multimodal_providers())["providers"]
        self.assertEqual(providers[0]["provider_id"], "test-local-omni")
        result = json.loads(mcp_server.analyze_image_asset(self.image_id, "Describe"))
        self.assertEqual(result["analysis"], "understood")
        self.assertEqual(result["model_id"], "test-model")

    def test_audio_transcription_and_sound_understanding(self):
        transcript = json.loads(mcp_server.transcribe_audio_asset(self.audio_id))
        self.assertEqual(transcript["transcript"], "hello there")
        analysis = json.loads(mcp_server.understand_audio_asset(self.audio_id))
        self.assertEqual(analysis["analysis"], "understood")

    def test_native_video_analysis(self):
        result = json.loads(mcp_server.analyze_video_asset(self.video_id))
        self.assertEqual(result["analysis"], "understood")

    def test_mcp_tools_enforce_actor_asset_ownership(self):
        with patch.object(mcp_server, "_actor_id", return_value="owner:b"):
            result = json.loads(mcp_server.analyze_image_asset(self.image_id))
        self.assertEqual(result["error"], "media_asset_not_found_or_not_owned")

if __name__ == "__main__": unittest.main()
