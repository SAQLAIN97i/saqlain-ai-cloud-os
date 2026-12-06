import base64
import io
import json
import tempfile
import unittest
from pathlib import Path
from wsgiref.util import setup_testing_defaults

from src.multimodal.models import Capability, PerceptionResult
from src.multimodal.pipeline import PerceptionService
from src.multimodal.router import ProviderRegistration, ProviderRouter
from src.multimodal.voice_library import VoiceLibraryStore
from src.tasks.api import create_app
from src.tasks.store import TaskStore
from src.video.assets import MediaAssetStore
from src.video.projects import VideoProjectStore

class FakePerceptionProvider:
    provider_id = "test-local-omni"
    model_id = "test-model"
    capabilities = frozenset(Capability)
    def __init__(self):
        self.requests = []
    def analyze(self, request):
        self.requests.append(request)
        return PerceptionResult(self.provider_id, self.model_id, "analysis complete", transcript="recognized speech")

class MultimodalAnalysisApiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.tasks = TaskStore(root / "tasks.json")
        self.assets = MediaAssetStore(root / "assets")
        self.voices = VoiceLibraryStore(root / "voices.json", self.assets)
        self.projects = VideoProjectStore(root / "projects.json")
        self.provider = FakePerceptionProvider()
        self.service = PerceptionService(self.assets, ProviderRouter([
            ProviderRegistration(self.provider, "local", 1)
        ]))
        self.app = create_app(
            self.tasks, "test-secret", authenticated_actor="owner:a",
            media_asset_store=self.assets, voice_library_store=self.voices,
            video_project_store=self.projects, perception_service=self.service,
        )

    def tearDown(self):
        self.temp.cleanup()

    def request(self, method, path, payload=None, app=None, token="test-secret"):
        app = app or self.app
        body = b"" if payload is None else json.dumps(payload).encode()
        environ = {}
        setup_testing_defaults(environ)
        environ.update({
            "REQUEST_METHOD": method, "PATH_INFO": path,
            "CONTENT_LENGTH": str(len(body)), "CONTENT_TYPE": "application/json",
            "HTTP_AUTHORIZATION": "Bearer " + token, "wsgi.input": io.BytesIO(body),
        })
        captured = {}
        raw = b"".join(app(environ, lambda status, headers: captured.update(status=status)))
        return captured["status"], json.loads(raw.decode())

    def save(self, owner, filename, mime, raw):
        return self.assets.save_base64(owner, filename, mime, base64.b64encode(raw).decode())["id"]

    def test_provider_discovery_and_image_analysis(self):
        status, providers = self.request("GET", "/multimodal/providers")
        self.assertTrue(status.startswith("200"))
        self.assertEqual(providers["providers"][0]["provider_id"], "test-local-omni")
        self.assertEqual(providers["providers"][0]["runtime_status"], "configured_not_probed")
        asset_id = self.save("owner:a", "photo.png", "image/png", b"\\x89PNG\\r\\n\\x1a\\nimage")
        status, result = self.request("POST", "/media/assets/" + asset_id + "/analyze", {"prompt": "Describe it"})
        self.assertTrue(status.startswith("200"))
        self.assertEqual(result["analysis"], "analysis complete")
        self.assertEqual(self.provider.requests[-1].required_capabilities, {Capability.VISION})

    def test_audio_transcription_and_sound_understanding_modes(self):
        asset_id = self.save("owner:a", "speech.wav", "audio/wav", b"RIFF0000WAVEaudio")
        status, transcribed = self.request("POST", "/media/assets/" + asset_id + "/analyze", {"mode": "transcribe"})
        self.assertTrue(status.startswith("200"))
        self.assertEqual(transcribed["transcript"], "recognized speech")
        self.assertIn(Capability.SPEECH_TO_TEXT, self.provider.requests[-1].required_capabilities)

        status, understood = self.request("POST", "/media/assets/" + asset_id + "/analyze", {"mode": "understand"})
        self.assertTrue(status.startswith("200"))
        self.assertIn(Capability.AUDIO_UNDERSTANDING, self.provider.requests[-1].required_capabilities)
        self.assertIn("non-speech audio events", self.provider.requests[-1].prompt)

    def test_native_video_analysis_and_owner_isolation(self):
        asset_id = self.save("owner:a", "clip.mp4", "video/mp4", b"0000ftypisomvideo")
        status, result = self.request("POST", "/media/assets/" + asset_id + "/analyze", {})
        self.assertTrue(status.startswith("200"))
        self.assertEqual(result["model_id"], "test-model")
        self.assertIn(Capability.VIDEO_UNDERSTANDING, self.provider.requests[-1].required_capabilities)

        other_app = create_app(self.tasks, "other-secret", authenticated_actor="owner:b",
                               media_asset_store=self.assets, perception_service=self.service)
        status, response = self.request("POST", "/media/assets/" + asset_id + "/analyze", {},
                                        app=other_app, token="other-secret")
        self.assertTrue(status.startswith("404"))
        self.assertEqual(response["error"], "media_asset_not_found_or_not_owned")

    def test_invalid_mode_and_missing_provider_fail_closed(self):
        asset_id = self.save("owner:a", "speech.wav", "audio/wav", b"RIFF0000WAVEaudio")
        status, invalid = self.request("POST", "/media/assets/" + asset_id + "/analyze", {"mode": "invented"})
        self.assertTrue(status.startswith("400"))
        empty = PerceptionService(self.assets, ProviderRouter())
        app = create_app(self.tasks, "test-secret", authenticated_actor="owner:a",
                         media_asset_store=self.assets, perception_service=empty)
        status, unavailable = self.request("POST", "/media/assets/" + asset_id + "/analyze", {}, app=app)
        self.assertTrue(status.startswith("503"))
        self.assertEqual(unavailable["error"], "local_model_unavailable")

    def test_media_deletion_respects_voice_and_storyboard_references(self):
        asset_id = self.save("owner:a", "voice.wav", "audio/wav", b"RIFF0000WAVEvoice")
        profile = self.voices.create("owner:a", "Narrator", asset_id, "Reference words")
        status, blocked = self.request("DELETE", "/media/assets/" + asset_id)
        self.assertTrue(status.startswith("409"))
        self.assertEqual(blocked["error"], "media_asset_in_use_by_voice_profile")
        self.voices.delete("owner:a", profile["id"])
        project = self.projects.create("owner:a", "Storyboard", "9:16", [{
            "narration": "Scene", "duration_seconds": 3, "asset_ids": [asset_id],
        }])
        status, blocked = self.request("DELETE", "/media/assets/" + asset_id)
        self.assertTrue(status.startswith("409"))
        self.assertEqual(blocked["error"], "media_asset_in_use_by_video_project")
        self.projects.update("owner:a", project["id"], "Storyboard", "9:16", [{
            "narration": "Scene", "duration_seconds": 3, "asset_ids": [],
        }])
        status, deleted = self.request("DELETE", "/media/assets/" + asset_id)
        self.assertTrue(status.startswith("200"))
        self.assertTrue(deleted["deleted"])

if __name__ == "__main__": unittest.main()
