import tempfile
import unittest
from pathlib import Path

from src.jobs.sqlite_queue import SQLiteJobQueue
from src.jobs.worker import Worker
from src.tasks.store import TaskStore
from src.agents.registry import AgentRegistry
from src.video.assets import MediaAssetStore
from src.video.outputs import RenderOutputStore
from src.video.projects import VideoProjectStore
from src.video.render_queue import QueuedVideoRenderAdapter, enqueue_video_render


class Mp4Renderer:
    def render(self, project, asset_reader, budget, heartbeat):
        return {"output_bytes": 12, "output_bytes_data": b"0000ftypdata", "mime_type": "video/mp4"}


class RenderQueueTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.projects = VideoProjectStore(root / "projects.json")
        self.assets = MediaAssetStore(root / "assets")
        self.outputs = RenderOutputStore(root / "outputs")
        self.queue = SQLiteJobQueue(root / "jobs.sqlite3")
        self.project = self.projects.create("owner-a", "clip", "9:16", [
            {"narration": "hello", "duration_seconds": 4}
        ])

    def tearDown(self):
        self.temp.cleanup()

    def test_enqueues_owner_checked_render_job(self):
        job = enqueue_video_render(self.queue, self.projects, "owner-a", self.project["id"])
        self.assertEqual(job["status"], "queued")
        self.assertEqual(job["agent_id"], "video-renderer")
        self.assertEqual(job["payload"]["owner_id"], "owner-a")
        self.assertEqual(self.queue.get(job["id"], owner_id="owner-b"), None)

    def test_rejects_other_owners_project_before_queueing(self):
        with self.assertRaises(LookupError):
            enqueue_video_render(self.queue, self.projects, "owner-b", self.project["id"])
        self.assertEqual(self.queue.list_jobs(), [])

    def test_adapter_persists_private_output(self):
        payload = {
            "project_id": self.project["id"], "owner_id": "owner-a", "__job_owner_id": "owner-a",
            "render_budget": {"preset": "draft"},
        }
        adapter = QueuedVideoRenderAdapter(
            self.projects, self.assets, self.outputs, Mp4Renderer()
        )
        result = adapter.execute(payload, lambda: True)
        output = self.outputs.read("owner-a", result["output"]["id"])
        self.assertEqual(output[0]["project_id"], self.project["id"])
        self.assertEqual(output[1], b"0000ftypdata")
        self.assertIsNone(self.outputs.read("owner-b", result["output"]["id"]))

    def test_adapter_rejects_tampered_owner_or_project(self):
        adapter = QueuedVideoRenderAdapter(
            self.projects, self.assets, self.outputs, Mp4Renderer()
        )
        with self.assertRaises(ValueError):
            adapter.execute({
                "project_id": self.project["id"], "owner_id": "owner-b", "__job_owner_id": "owner-a",
                "render_budget": {"preset": "draft"},
            }, lambda: True)


    def test_worker_uses_queue_owner_not_payload_owner(self):
        agents = AgentRegistry(Path(self.temp.name) / "agents.json")
        agents.register("video-renderer", "Video Renderer", "Render", owner_id="owner-a")
        agents.update_state("video-renderer", "configured", owner_id="owner-a")
        job = self.queue.enqueue("render:" + self.project["id"], "video-renderer", {
            "project_id": self.project["id"], "owner_id": "owner-b",
            "render_budget": {"preset": "draft"},
        }, owner_id="owner-a", max_attempts=1)
        adapter = QueuedVideoRenderAdapter(self.projects, self.assets, self.outputs, Mp4Renderer())
        result = Worker(self.queue, agents, {"video-renderer": adapter}, "render-worker").run_once()
        self.assertEqual(result["job"]["id"], job["id"])
        self.assertEqual(result["job"]["status"], "failed")
        self.assertEqual(result["job"]["last_error"], "adapter_error:ValueError")
        self.assertEqual(self.outputs.list_outputs("owner-a"), [])


    def test_video_renderer_worker_runs_with_task_store_and_no_per_owner_agent_stub(self):
        agents = AgentRegistry(Path(self.temp.name) / "agents.json")
        tasks = TaskStore(Path(self.temp.name) / "tasks.json")
        adapter = QueuedVideoRenderAdapter(self.projects, self.assets, self.outputs, Mp4Renderer())
        job = enqueue_video_render(self.queue, self.projects, "owner-a", self.project["id"])
        worker = Worker(self.queue, agents, {"video-renderer": adapter},
                        "render-worker", tasks=tasks)
        result = worker.run_once()
        self.assertEqual(result["job"]["id"], job["id"])
        self.assertEqual(result["job"]["status"], "completed")
        self.assertEqual(len(self.outputs.list_outputs("owner-a")), 1)

    def test_adapter_rejects_invalid_output_type_and_bytes(self):
        class BadRenderer:
            def render(self, project, asset_reader, budget, heartbeat):
                return {"output_bytes": 1, "output_bytes_data": b"bad", "mime_type": "video/mp4"}
        adapter = QueuedVideoRenderAdapter(
            self.projects, self.assets, self.outputs, BadRenderer()
        )
        with self.assertRaises(ValueError):
            adapter.execute({
                "project_id": self.project["id"], "owner_id": "owner-a", "__job_owner_id": "owner-a",
                "render_budget": {"preset": "draft"},
            }, lambda: True)


if __name__ == "__main__":
    unittest.main()
