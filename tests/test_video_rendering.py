import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from src.video.projects import VideoProjectStore
from src.video.rendering import build_render_payload, execute_render, validate_render_budget


class FakeRenderer:
    def render(self, project, asset_reader, budget, heartbeat):
        self.project = project
        self.budget = budget
        return {"output_bytes": 1024, "artifact_id": "opaque-output-id"}


class VideoRenderingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = VideoProjectStore(Path(self.temp.name) / "projects.json")
        self.project = self.store.create(
            "owner-a", "Short", "9:16",
            [{"narration": "Hello", "duration_seconds": 5}],
        )

    def tearDown(self):
        self.temp.cleanup()

    def test_builds_minimal_owner_checked_queue_payload(self):
        payload = build_render_payload(self.store, "owner-a", self.project["id"])
        self.assertEqual(set(payload), {"project_id", "render_budget"})
        self.assertEqual(payload["project_id"], self.project["id"])
        self.assertEqual(payload["render_budget"]["fps"], 24)

    def test_cannot_enqueue_another_owners_project(self):
        with self.assertRaises(LookupError):
            build_render_payload(self.store, "owner-b", self.project["id"])

    def test_rejects_unsafe_or_unbounded_render_settings(self):
        for budget in (
            {"command": "ffmpeg"},
            {"max_wall_seconds": 1801},
            {"fps": 120},
            {"width": 721},
            {"max_output_bytes": 999_999_999},
            {"max_duration_seconds": 901},
        ):
            with self.subTest(budget=budget), self.assertRaises(ValueError):
                validate_render_budget(budget)

    def test_executes_only_injected_renderer_and_checks_output(self):
        renderer = FakeRenderer()
        result = execute_render(renderer, self.project, lambda asset_id: b"", {
            "preset": "draft"
        }, lambda: True)
        self.assertEqual(result["output_bytes"], 1024)
        self.assertEqual(renderer.budget["preset"], "draft")

    def test_refuses_execution_after_lease_loss(self):
        with self.assertRaisesRegex(RuntimeError, "lease was lost"):
            execute_render(FakeRenderer(), self.project, lambda asset_id: b"", {}, lambda: False)


    def test_renderer_wall_clock_budget_is_checked_at_heartbeat(self):
        class HeartbeatRenderer:
            def render(self, project, asset_reader, budget, heartbeat):
                heartbeat()
                return {"output_bytes": 1}
        with patch("src.video.rendering.time.monotonic", side_effect=[0.0, 2.0]):
            with self.assertRaisesRegex(TimeoutError, "wall-clock budget"):
                execute_render(HeartbeatRenderer(), self.project, lambda asset_id: b"", {
                    "max_wall_seconds": 1
                }, lambda: True)

    def test_rejects_oversized_renderer_output(self):
        class Oversized:
            def render(self, project, asset_reader, budget, heartbeat):
                return {"output_bytes": budget["max_output_bytes"] + 1}
        with self.assertRaisesRegex(ValueError, "size limit"):
            execute_render(Oversized(), self.project, lambda asset_id: b"", {}, lambda: True)


if __name__ == "__main__":
    unittest.main()
