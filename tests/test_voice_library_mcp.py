import base64
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.tasks import mcp_server
from src.video.assets import MediaAssetStore
from src.video.projects import VideoProjectStore

class VoiceLibraryMCPTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.env = patch.dict(os.environ, {
            "SAQLAIN_ACTOR_ID": "owner:a",
            "MEDIA_ASSETS_ROOT": str(root / "assets"),
            "VOICE_LIBRARY_PATH": str(root / "voices.json"),
            "VIDEO_PROJECTS_PATH": str(root / "projects.json"),
            "SAQLAIN_TTS_ENABLED": "1",
        })
        self.env.start()
        self.assets = MediaAssetStore(root / "assets")
        self.audio = self.assets.save_base64(
            "owner:a", "voice.wav", "audio/wav",
            base64.b64encode(b"RIFF0000WAVEvoice-sample").decode(),
        )

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def test_create_list_delete_voice_profiles_and_keep_reference_asset(self):
        created = json.loads(mcp_server.create_voice_profile(
            "Hindi Narrator", self.audio["id"], "Namaste, this is a reference sample.",
            language="hi-IN", instructions="Warm documentary narration",
        ))
        profile = created["profile"]
        self.assertEqual(profile["owner_id"], "owner:a")
        listed = json.loads(mcp_server.list_voice_profiles())
        self.assertEqual(listed["profiles"][0]["id"], profile["id"])
        blocked = json.loads(mcp_server.delete_media_asset(self.audio["id"]))
        self.assertEqual(blocked["error"], "media_asset_in_use_by_voice_profile")
        deleted = json.loads(mcp_server.delete_voice_profile(profile["id"]))
        self.assertTrue(deleted["deleted"])
        self.assertIsNotNone(self.assets.read_bytes("owner:a", self.audio["id"]))
        self.assertTrue(json.loads(mcp_server.delete_media_asset(self.audio["id"]))["deleted"])

    def test_voice_profiles_are_scoped_to_actor(self):
        profile = json.loads(mcp_server.create_voice_profile(
            "Private", self.audio["id"], "Private transcript"
        ))["profile"]
        with patch.dict(os.environ, {"SAQLAIN_ACTOR_ID": "owner:b"}):
            self.assertEqual(json.loads(mcp_server.list_voice_profiles()), {"profiles": []})
            self.assertFalse(json.loads(mcp_server.delete_voice_profile(profile["id"]))["deleted"])


    def test_voice_profile_cannot_be_deleted_while_storyboard_uses_it(self):
        profile = json.loads(mcp_server.create_voice_profile(
            "Narrator", self.audio["id"], "Reference words"
        ))["profile"]
        store = VideoProjectStore(Path(self.temp.name) / "projects.json")
        project = store.create("owner:a", "Using voice", "9:16", [{
            "narration": "Hello", "duration_seconds": 3,
            "voice_profile": profile["id"],
        }])
        blocked = json.loads(mcp_server.delete_voice_profile(profile["id"]))
        self.assertEqual(blocked["error"], "voice_profile_in_use_by_video_project")
        updated = json.loads(mcp_server.update_video_project(
            project["id"], "Using voice", "9:16",
            json.dumps([{"narration": "Hello", "duration_seconds": 3, "voice_profile": "default"}]),
        ))
        self.assertIn("project", updated)
        deleted = json.loads(mcp_server.delete_voice_profile(profile["id"]))
        self.assertTrue(deleted["deleted"])

    def test_update_video_project_assigns_voice_profile_id(self):
        store = VideoProjectStore(Path(self.temp.name) / "projects.json")
        project = store.create("owner:a", "Narrated", "9:16", [{
            "narration": "Namaste", "duration_seconds": 3,
        }])
        profile = json.loads(mcp_server.create_voice_profile(
            "Narrator", self.audio["id"], "Namaste, this is the reference sample."
        ))["profile"]
        scenes = [{
            "narration": "Namaste", "duration_seconds": 3,
            "voice_profile": profile["id"], "language": "hi-IN",
            "delivery_style": "Warm documentary narration",
        }]
        updated = json.loads(mcp_server.update_video_project(
            project["id"], "Narrated", "9:16", json.dumps(scenes)
        ))
        self.assertEqual(updated["project"]["scenes"][0]["voice_profile"], profile["id"])
        self.assertEqual(updated["project"]["scenes"][0]["language"], "hi-IN")
        invalid = json.loads(mcp_server.update_video_project(
            project["id"], "Narrated", "9:16",
            json.dumps([{"narration": "Hello", "voice_profile": "not-a-real-profile"}]),
        ))
        self.assertEqual(invalid["error"], "voice_profile_not_found_or_not_owned")

    def test_update_project_rejects_invalid_json_and_other_owner(self):
        store = VideoProjectStore(Path(self.temp.name) / "projects.json")
        project = store.create("owner:a", "Owned", "9:16", [{"narration": "Hello"}])
        self.assertEqual(json.loads(mcp_server.update_video_project(
            project["id"], "Owned", "9:16", "not json"
        ))["error"], "invalid_scenes_json")
        with patch.dict(os.environ, {"SAQLAIN_ACTOR_ID": "owner:b"}):
            self.assertEqual(json.loads(mcp_server.update_video_project(
                project["id"], "Owned", "9:16", json.dumps([{"narration": "Hello"}])
            ))["error"], "video_project_not_found")

if __name__ == "__main__": unittest.main()
