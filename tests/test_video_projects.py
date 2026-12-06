import json
import tempfile
import unittest
from pathlib import Path

from src.video.projects import VideoProjectStore


class VideoProjectStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.store = VideoProjectStore(Path(self.temp_dir.name) / "projects.json")
        self.scenes = [
            {"narration": "A curious cat enters.", "visual_prompt": "A playful 3D cat in a sunny room.", "duration_seconds": 4},
            {"narration": "The cat finds a box.", "visual_prompt": "The cat investigates a cardboard box.", "duration_seconds": 6},
        ]

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_create_list_get_and_persistence(self):
        project = self.store.create("user:alice", "Cat short", "9:16", self.scenes)
        self.assertEqual(project["status"], "planned")
        self.assertEqual(project["total_duration_seconds"], 10.0)
        self.assertEqual(self.store.list_projects("user:alice")[0]["id"], project["id"])
        self.assertEqual(self.store.get("user:alice", project["id"])["title"], "Cat short")
        reopened = VideoProjectStore(self.store.path)
        self.assertEqual(reopened.get("user:alice", project["id"])["scenes"][1]["duration_seconds"], 6.0)

    def test_owner_isolation(self):
        project = self.store.create("user:alice", "Private storyboard", "16:9", self.scenes)
        self.assertEqual(self.store.list_projects("user:bob"), [])
        self.assertIsNone(self.store.get("user:bob", project["id"]))

    def test_validates_aspect_ratio_scene_count_and_duration(self):
        with self.assertRaises(ValueError):
            self.store.create("user:alice", "Bad", "3:2", self.scenes)
        with self.assertRaises(ValueError):
            self.store.create("user:alice", "Empty", "9:16", [])
        with self.assertRaises(ValueError):
            self.store.create("user:alice", "Bad duration", "9:16", [{"duration_seconds": 121}])

    def test_rejects_unknown_scene_fields_and_invalid_asset_ids(self):
        with self.assertRaises(ValueError):
            self.store.create("user:alice", "Bad fields", "9:16", [{"shell": "rm -rf"}])
        with self.assertRaises(ValueError):
            self.store.create("user:alice", "Bad asset", "9:16", [{"asset_ids": ["../../secret"]}])

    def test_rejects_oversized_scene_text_and_invalid_owner(self):
        with self.assertRaises(ValueError):
            self.store.create("user:alice", "Long", "9:16", [{"narration": "x" * 4001}])
        with self.assertRaises(ValueError):
            self.store.create("", "Bad owner", "9:16", self.scenes)

    def test_validates_and_persists_scene_voice_configuration(self):
        project = self.store.create("user:alice", "Voice test", "9:16", [{
            "narration": "Hello", "voice_profile": "Morgan", "language": "hi-IN",
            "speech_speed": 1.25, "delivery_style": "Warm and energetic",
        }])
        scene = project["scenes"][0]
        self.assertEqual(scene["voice_profile"], "Morgan")
        self.assertEqual(scene["language"], "hi-IN")
        self.assertEqual(scene["speech_speed"], 1.25)
        self.assertEqual(scene["delivery_style"], "Warm and energetic")
        with self.assertRaises(ValueError):
            self.store.create("user:alice", "Bad speed", "9:16", [{"speech_speed": 5}])
        with self.assertRaises(ValueError):
            self.store.create("user:alice", "Bad language", "9:16", [{"language": "not a tag"}])


    def test_update_persists_scene_voice_selection_and_is_owner_scoped(self):
        project = self.store.create("user:alice", "Voice edit", "9:16", self.scenes)
        scenes = [{"narration": "Line", "voice_profile": "Hero", "language": "hi-IN",
                   "speech_speed": 1.2, "delivery_style": "Excited"}]
        updated = self.store.update("user:alice", project["id"], "Voice edit", "9:16", scenes)
        self.assertEqual(updated["scenes"][0]["voice_profile"], "Hero")
        self.assertEqual(updated["scenes"][0]["speech_speed"], 1.2)
        self.assertIsNone(self.store.update("user:bob", project["id"], "No access", "9:16", scenes))
        reopened = VideoProjectStore(self.store.path)
        self.assertEqual(reopened.get("user:alice", project["id"])["scenes"][0]["voice_profile"], "Hero")


    def test_attach_scene_asset_is_atomic_owner_scoped_and_puts_new_asset_first(self):
        project = self.store.create("user:alice", "Generated images", "9:16", self.scenes)
        asset_a = "11111111-1111-4111-8111-111111111111"
        asset_b = "22222222-2222-4222-8222-222222222222"
        updated = self.store.attach_scene_asset("user:alice", project["id"], 1, asset_a)
        self.assertEqual(updated["scenes"][0]["asset_ids"], [asset_a])
        updated = self.store.attach_scene_asset("user:alice", project["id"], 1, asset_b)
        self.assertEqual(updated["scenes"][0]["asset_ids"], [asset_b, asset_a])
        self.assertIsNone(self.store.attach_scene_asset("user:bob", project["id"], 1, asset_a))
        self.assertEqual(self.store.get("user:alice", project["id"])["scenes"][0]["asset_ids"],
                         [asset_b, asset_a])

    def test_attach_scene_asset_rejects_invalid_scene_and_asset_ids(self):
        project = self.store.create("user:alice", "Generated images", "9:16", self.scenes)
        with self.assertRaises(IndexError):
            self.store.attach_scene_asset("user:alice", project["id"], 3,
                                          "11111111-1111-4111-8111-111111111111")
        with self.assertRaises(ValueError):
            self.store.attach_scene_asset("user:alice", project["id"], 1, "../secret")


    def test_update_accepts_unchanged_derived_scene_numbers_from_loaded_project(self):
        project = self.store.create("user:alice", "Round trip", "9:16", self.scenes)
        loaded_scenes = self.store.get("user:alice", project["id"])["scenes"]
        updated = self.store.update(
            "user:alice", project["id"], "Round trip saved", "9:16", loaded_scenes
        )
        self.assertEqual(updated["title"], "Round trip saved")
        self.assertEqual([scene["scene_number"] for scene in updated["scenes"]], [1, 2])

    def test_update_rejects_tampered_derived_scene_number(self):
        project = self.store.create("user:alice", "Round trip", "9:16", self.scenes)
        loaded_scenes = self.store.get("user:alice", project["id"])["scenes"]
        loaded_scenes[0]["scene_number"] = 2
        with self.assertRaises(ValueError):
            self.store.update("user:alice", project["id"], "Tampered", "9:16", loaded_scenes)

    def test_invalid_store_is_not_overwritten(self):
        self.store.path.write_text("not json", encoding="utf-8")
        with self.assertRaises(RuntimeError):
            self.store.create("user:alice", "Do not overwrite", "9:16", self.scenes)
        self.assertEqual(self.store.path.read_text(encoding="utf-8"), "not json")


if __name__ == "__main__":
    unittest.main()
