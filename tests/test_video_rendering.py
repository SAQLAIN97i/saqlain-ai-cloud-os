import tempfile
import unittest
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

    def test_rejects_unsafe_render_settings_and_invalid_duration_limits(self):
        for budget in (
            {"command": "ffmpeg"}, {"fps": 120}, {"width": 721},
            {"max_duration_seconds": 0}, {"max_duration_seconds": -1},
            {"max_duration_seconds": True}, {"max_duration_seconds": 1.5},
        ):
            with self.subTest(budget=budget), self.assertRaises(ValueError):
                validate_render_budget(budget)

    def test_render_duration_is_unlimited_by_default_and_can_be_capped_explicitly(self):
        self.assertIsNone(validate_render_budget({})["max_duration_seconds"])
        self.assertEqual(validate_render_budget({"max_duration_seconds": 1801})["max_duration_seconds"], 1801)
        self.assertEqual(validate_render_budget({"max_duration_seconds": 3600})["max_duration_seconds"], 3600)

    def test_unlimited_duration_allows_long_storyboard(self):
        long_project = dict(self.project)
        long_project["total_duration_seconds"] = 1801
        class CaptureRenderer:
            def render(self, project, asset_reader, budget, heartbeat):
                self.budget = budget
                return {"output_bytes": 1}
        renderer = CaptureRenderer()
        execute_render(renderer, long_project, lambda asset_id: b"", {}, lambda: True)
        self.assertIsNone(renderer.budget["max_duration_seconds"])

    def test_explicit_duration_cap_is_enforced_for_long_projects(self):
        long_project = dict(self.project)
        long_project["total_duration_seconds"] = 1801
        with self.assertRaisesRegex(ValueError, "exceeds the render budget"):
            execute_render(FakeRenderer(), long_project, lambda asset_id: b"", {
                "max_duration_seconds": 1800
            }, lambda: True)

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



    def test_no_wall_clock_timeout_is_injected_into_render_budget(self):
        class LongRunningRenderer:
            def render(self, project, asset_reader, budget, heartbeat):
                self.budget = budget
                self.heartbeats = [heartbeat(), heartbeat(), heartbeat()]
                return {"output_bytes": 1}
        renderer = LongRunningRenderer()
        result = execute_render(renderer, self.project, lambda asset_id: b"", {}, lambda: True)
        self.assertEqual(result["output_bytes"], 1)
        self.assertNotIn("max_wall_seconds", renderer.budget)
        self.assertEqual(renderer.heartbeats, [True, True, True])

    def test_render_budget_has_no_fixed_output_byte_ceiling(self):
        normalized = validate_render_budget({"preset": "standard"})
        self.assertNotIn("max_output_bytes", normalized)

    def test_renderer_output_larger_than_250_mb_is_not_rejected_by_app_limit(self):
        class LargeOutput:
            def render(self, project, asset_reader, budget, heartbeat):
                return {"output_bytes": 250_000_001}
        result = execute_render(LargeOutput(), self.project, lambda asset_id: b"", {}, lambda: True)
        self.assertEqual(result["output_bytes"], 250_000_001)


if __name__ == "__main__":
    unittest.main()
