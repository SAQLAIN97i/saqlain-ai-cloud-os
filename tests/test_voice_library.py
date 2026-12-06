import base64
import tempfile
import unittest
from pathlib import Path

from src.multimodal.voice_library import VoiceLibraryStore
from src.video.assets import MediaAssetStore

class VoiceLibraryStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.assets = MediaAssetStore(Path(self.temp.name) / "assets")
        self.library = VoiceLibraryStore(Path(self.temp.name) / "voices.json", self.assets)
        self.wav = b"RIFF0000WAVEprivate-sample"
        self.asset = self.assets.save_base64(
            "owner:a", "reference.wav", "audio/wav", base64.b64encode(self.wav).decode()
        )

    def tearDown(self):
        self.temp.cleanup()

    def create(self, owner="owner:a", name="Hindi Narrator"):
        return self.library.create(
            owner, name, self.asset["id"], "This is the exact reference transcript.",
            language="hi-IN", instructions="Warm, clear narration",
        )

    def test_create_list_get_and_persist_voice_profile(self):
        profile = self.create()
        reopened = VoiceLibraryStore(self.library.path, self.assets)
        self.assertEqual(profile["owner_id"], "owner:a")
        self.assertEqual(reopened.list_profiles("owner:a")[0]["id"], profile["id"])
        self.assertEqual(reopened.get("owner:a", profile["id"])["language"], "hi-IN")
        self.assertEqual(reopened.get("owner:a", profile["id"])["reference_asset_id"], self.asset["id"])

    def test_voice_profiles_are_owner_scoped(self):
        profile = self.create()
        self.assertEqual(self.library.list_profiles("owner:b"), [])
        self.assertIsNone(self.library.get("owner:b", profile["id"]))
        self.assertFalse(self.library.delete("owner:b", profile["id"]))

    def test_rejects_non_audio_or_other_owners_reference_assets(self):
        text_asset = self.assets.save_base64(
            "owner:a", "image.png", "image/png",
            base64.b64encode(b"\\x89PNG\\r\\n\\x1a\\nimage").decode(),
        )
        with self.assertRaises(ValueError):
            self.library.create("owner:a", "Bad", text_asset["id"], "transcript")
        with self.assertRaises(LookupError):
            self.library.create("owner:b", "Private", self.asset["id"], "transcript")

    def test_rejects_duplicate_names_and_invalid_language_or_transcript(self):
        self.create()
        with self.assertRaises(ValueError):
            self.create(name="hindi narrator")
        with self.assertRaises(ValueError):
            self.library.create("owner:a", "Bad lang", self.asset["id"], "transcript", language="not a tag")
        with self.assertRaises(ValueError):
            self.library.create("owner:a", "Bad transcript", self.asset["id"], " ")

    def test_delete_profile_keeps_source_audio_asset(self):
        profile = self.create()
        self.assertTrue(self.library.delete("owner:a", profile["id"]))
        self.assertIsNone(self.library.get("owner:a", profile["id"]))
        self.assertIsNotNone(self.assets.read_bytes("owner:a", self.asset["id"]))

    def test_corrupt_voice_store_is_not_overwritten(self):
        self.library.path.write_text("not json", encoding="utf-8")
        with self.assertRaises(RuntimeError):
            self.create()
        self.assertEqual(self.library.path.read_text(encoding="utf-8"), "not json")

if __name__ == "__main__": unittest.main()
