import io
import json
import tempfile
import unittest
from pathlib import Path
from urllib.parse import quote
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
        return PerceptionResult(self.provider_id, self.model_id, "analysis complete", transcript="hello world")

class MultimodalApiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.tasks = TaskStore(root / "tasks.json")
        self.assets = MediaAssetStore(root / "assets")
        self.voices = VoiceLibraryStore(root / "voices.json", self.assets)
        self.projects = VideoProjectStore(root / "projects.json")
        self.provider = FakePerceptionProvider()
        self.service = PerceptionService(
            self.assets, ProviderRouter([ProviderRegistration(self.provider, "local", 1)])
        )
        self.app = create_app(
            self.tasks, "test-secret", authenticated_actor="owner:a",
            media_asset_store=self.assets, voice_library_store=self.voices,
            video_project_store=self.projects, perception_service=self.service,
        )

    def tearDown(self):
        self.temp.cleanup()

    def request(self, method, path, payload=None, app=None, token="test-secret", raw_body=None, content_type="application/json", extra_headers=None):
        app = app or self.app
        body = raw_body if raw_body is not None else (b"" if payload is None else json.dumps(payload).encode())
        environ = {}
        setup_testing_defaults(environ)
        environ.update({
            "REQUEST_METHOD": method, "PATH_INFO": path,
            "CONTENT_LENGTH": str(len(body)), "CONTENT_TYPE": content_type,
            "HTTP_AUTHORIZATION": "Bearer " + token, "wsgi.input": io.BytesIO(body),
        })
        for key, value in (extra_headers or {}).items():
            environ[key] = value
        captured = {}
        raw = b"".join(app(environ, lambda status, headers: captured.update(status=status)))
        return captured["status"], json.loads(raw.decode())

    def upload(self, filename, mime, raw):
        status, response = self.request(
            "POST", "/media/assets", raw_body=raw, content_type=mime,
            extra_headers={"HTTP_X_FILENAME": quote(filename)},
        )
        self.assertTrue(status.startswith("201"))
        return response["asset"]["id"]

    def test_provider_discovery_upload_listing_and_image_analysis(self):
        status, providers = self.request("GET", "/multimodal/providers")
        self.assertTrue(status.startswith("200"))
        self.assertEqual(providers["providers"][0]["runtime_status"], "configured_not_probed")
        asset_id = self.upload("photo.png", "image/png", b"\\x89PNG\\r\\n\\x1a\\nimage")
        status, assets = self.request("GET", "/media/assets")
        self.assertTrue(status.startswith("200"))
        self.assertEqual(assets["assets"][0]["id"], asset_id)
        status, result = self.request("POST", "/multimodal/analyze", {
            "kind": "image", "asset_id": asset_id, "prompt": "Describe this image",
        })
        self.assertTrue(status.startswith("200"))
        self.assertEqual(result["result"]["analysis"], "analysis complete")

    def test_audio_transcription_and_native_video_analysis(self):
        audio_id = self.upload("speech.wav", "audio/wav", b"RIFF0000WAVEaudio")
        status, audio = self.request("POST", "/multimodal/analyze", {
            "kind": "audio", "asset_id": audio_id, "transcribe": True,
        })
        self.assertTrue(status.startswith("200"))
        self.assertEqual(audio["result"]["transcript"], "hello world")

        video_id = self.upload("clip.mp4", "video/mp4", b"0000ftypisomvideo")
        status, video = self.request("POST", "/multimodal/analyze", {
            "kind": "video", "asset_id": video_id, "prompt": "Summarize the clip",
        })
        self.assertTrue(status.startswith("200"))
        self.assertEqual(video["result"]["model_id"], "test-model")

    def test_audio_event_mode_and_owner_isolation(self):
        audio_id = self.upload("sound.wav", "audio/wav", b"RIFF0000WAVEaudio")
        status, response = self.request("POST", "/multimodal/analyze", {
            "kind": "audio", "asset_id": audio_id, "transcribe": False, "prompt": "",
        })
        self.assertTrue(status.startswith("200"))
        self.assertEqual(self.provider.requests[-1].required_capabilities, {Capability.AUDIO_UNDERSTANDING})
        self.assertIn("non-speech sounds", self.provider.requests[-1].prompt)

        other_app = create_app(
            self.tasks, "other-secret", authenticated_actor="owner:b",
            media_asset_store=self.assets, perception_service=self.service,
        )
        status, response = self.request("POST", "/multimodal/analyze", {
            "kind": "audio", "asset_id": audio_id,
        }, app=other_app, token="other-secret")
        self.assertTrue(status.startswith("404"))
        self.assertEqual(response["error"], "media_asset_not_found_or_not_owned")

    def test_asset_deletion_is_blocked_while_referenced(self):
        audio_id = self.upload("voice.wav", "audio/wav", b"RIFF0000WAVEvoice")
        profile = self.voices.create("owner:a", "Narrator", audio_id, "Hello there")
        status, blocked = self.request("DELETE", "/media/assets/" + audio_id)
        self.assertTrue(status.startswith("409"))
        self.assertEqual(blocked["error"], "media_asset_in_use_by_voice_profile")
        self.voices.delete("owner:a", profile["id"])

        project = self.projects.create("owner:a", "Using asset", "9:16", [{
            "narration": "Scene narration", "duration_seconds": 3, "asset_ids": [audio_id],
        }])
        status, blocked = self.request("DELETE", "/media/assets/" + audio_id)
        self.assertTrue(status.startswith("409"))
        self.assertEqual(blocked["error"], "media_asset_in_use_by_video_project")
        self.projects.update("owner:a", project["id"], "Using asset", "9:16", [{
            "narration": "Scene narration", "duration_seconds": 3, "asset_ids": [],
        }])
        status, deleted = self.request("DELETE", "/media/assets/" + audio_id)
        self.assertTrue(status.startswith("200"))
        self.assertTrue(deleted["deleted"])

    def test_unconfigured_provider_fails_closed(self):
        empty = PerceptionService(self.assets, ProviderRouter())
        app = create_app(self.tasks, "test-secret", authenticated_actor="owner:a",
                         media_asset_store=self.assets, perception_service=empty)
        image_id = self.upload("empty.png", "image/png", b"\\x89PNG\\r\\n\\x1a\\nimage")
        status, response = self.request("POST", "/multimodal/analyze", {
            "kind": "image", "asset_id": image_id,
        }, app=app)
        self.assertTrue(status.startswith("503"))
        self.assertEqual(response["error"], "perception_provider_unavailable")

if __name__ == "__main__": unittest.main()
