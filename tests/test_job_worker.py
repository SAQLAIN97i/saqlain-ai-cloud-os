import tempfile
import unittest
from pathlib import Path

from src.agents.registry import AgentRegistry
from src.jobs.sqlite_queue import SQLiteJobQueue
from src.jobs.worker import Worker


class EchoAdapter:
    def __init__(self, result=None, error=None, heartbeat_result=True):
        self.result = result or {"ok": True}
        self.error = error
        self.heartbeat_result = heartbeat_result
        self.called = False

    def execute(self, payload, heartbeat):
        self.called = True
        self.payload = payload
        self.heartbeat_result = heartbeat()
        if self.error:
            raise self.error
        return self.result


class WorkerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.queue = SQLiteJobQueue(root / "jobs.sqlite3")
        self.agents = AgentRegistry(root / "agents.json")
        self.agents.register("research", "Research", "Research")
        self.agents.update_state("research", "configured")

    def tearDown(self):
        self.temp.cleanup()

    def enqueue(self):
        return self.queue.enqueue("task-1", "research", {"prompt": "find sources"})

    def test_executes_only_injected_adapter_and_acknowledges(self):
        job = self.enqueue()
        adapter = EchoAdapter({"sources": 3})
        worker = Worker(self.queue, self.agents, {"research": adapter}, "worker-a")
        result = worker.run_once()
        self.assertTrue(adapter.called)
        self.assertEqual(adapter.payload["prompt"], "find sources")
        self.assertTrue(adapter.heartbeat_result)
        self.assertEqual(result["job"]["id"], job["id"])
        self.assertEqual(result["job"]["status"], "completed")
        self.assertEqual(self.queue.get(job["id"])["result"], {"sources": 3})
        self.assertEqual(result["result"], {"sources": 3})

    def test_empty_queue_returns_none(self):
        worker = Worker(self.queue, self.agents, {}, "worker-a")
        self.assertIsNone(worker.run_once())

    def test_worker_with_no_adapters_does_not_claim_or_mutate_jobs(self):
        job = self.enqueue()
        worker = Worker(self.queue, self.agents, {}, "worker-a")
        self.assertIsNone(worker.run_once())
        self.assertEqual(self.queue.get(job["id"])["status"], "queued")
        self.assertEqual(self.queue.get(job["id"])["attempts"], 0)

    def test_worker_only_claims_jobs_for_its_injected_adapters(self):
        job = self.queue.enqueue("task-coding", "coding", {"code": "x"})
        worker = Worker(self.queue, self.agents, {"research": EchoAdapter()}, "research-worker")
        self.assertIsNone(worker.run_once())
        self.assertEqual(self.queue.get(job["id"])["status"], "queued")
        self.assertEqual(self.queue.get(job["id"])["attempts"], 0)

    def test_agent_must_be_ready(self):
        self.agents.update_state("research", "offline")
        adapter = EchoAdapter()
        self.enqueue()
        result = Worker(self.queue, self.agents, {"research": adapter}, "worker-a").run_once()
        self.assertFalse(adapter.called)
        self.assertEqual(result["job"]["last_error"], "agent_not_ready")


    def test_reserved_image_generation_adapter_uses_queue_owner_without_task_or_agent_stub(self):
        from src.tasks.store import TaskStore
        task_store = TaskStore(Path(self.temp.name) / "tasks.json")
        job = self.queue.enqueue(
            "image:project:1", "storyboard-image-generator", {"project_id": "project"},
            owner_id="owner:a",
        )
        adapter = EchoAdapter({"asset_id": "generated"})
        worker = Worker(
            self.queue, self.agents,
            {"storyboard-image-generator": adapter},
            "image-worker", tasks=task_store,
        )
        result = worker.run_once()
        self.assertEqual(result["job"]["id"], job["id"])
        self.assertEqual(result["job"]["status"], "completed")
        self.assertEqual(adapter.payload["__job_owner_id"], "owner:a")

    def test_adapter_exception_is_retried(self):
        self.enqueue()
        adapter = EchoAdapter(error=RuntimeError("private details"))
        result = Worker(self.queue, self.agents, {"research": adapter}, "worker-a").run_once()
        self.assertEqual(result["error"], "adapter_execution_failed")
        self.assertEqual(result["job"]["status"], "queued")
        self.assertNotIn("private details", result["job"]["last_error"])

    def test_non_dictionary_result_is_failure(self):
        self.enqueue()
        adapter = EchoAdapter(result=["not", "an", "object"])
        result = Worker(self.queue, self.agents, {"research": adapter}, "worker-a").run_once()
        self.assertEqual(result["job"]["status"], "queued")
        self.assertEqual(result["job"]["last_error"], "adapter_error:TypeError")


    def test_worker_never_claims_another_owners_job(self):
        self.agents.register("research", "Alice Research", "Research", owner_id="alice")
        self.agents.update_state("research", "configured", owner_id="alice")
        alice = self.queue.enqueue("alice-task", "research", {"prompt": "alice"}, owner_id="alice")
        bob = self.queue.enqueue("bob-task", "research", {"prompt": "bob"}, owner_id="bob")
        adapter = EchoAdapter()
        worker = Worker(self.queue, self.agents, {"research": adapter}, "alice-worker", owner_id="alice")
        result = worker.run_once()
        self.assertEqual(result["job"]["id"], alice["id"])
        self.assertEqual(result["job"]["owner_id"], "alice")
        self.assertTrue(adapter.called)
        self.assertEqual(self.queue.get(bob["id"], owner_id="bob")["status"], "queued")

if __name__ == "__main__":
    unittest.main()
