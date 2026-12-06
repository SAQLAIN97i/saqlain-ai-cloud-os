import tempfile
import unittest
from pathlib import Path

from src.tasks.store import TaskStore, VALID_STATUSES


class TaskStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.store = TaskStore(Path(self.temp_dir.name) / "data" / "tasks.json")

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_create_and_retrieve_task(self):
        task = self.store.create_task("Research topic", "Find reliable sources")
        self.assertEqual(task["status"], "queued")
        self.assertEqual(self.store.get_task(task["id"])["title"], "Research topic")

    def test_list_tasks(self):
        self.store.create_task("One")
        self.store.create_task("Two")
        self.assertEqual(len(self.store.list_tasks()), 2)

    def test_update_status(self):
        task = self.store.create_task("Build dashboard")
        updated = self.store.update_status(task["id"], "running")
        self.assertEqual(updated["status"], "running")
        self.assertIn(updated["status"], VALID_STATUSES)

    def test_unknown_task_returns_none(self):
        self.assertIsNone(self.store.get_task("missing"))
        self.assertIsNone(self.store.update_status("missing", "completed"))

    def test_rejects_empty_title(self):
        with self.assertRaises(ValueError):
            self.store.create_task("   ")

    def test_rejects_overlong_title(self):
        with self.assertRaises(ValueError):
            self.store.create_task("x" * 161)

    def test_rejects_overlong_description(self):
        with self.assertRaises(ValueError):
            self.store.create_task("Valid", "x" * 4001)

    def test_rejects_invalid_status(self):
        task = self.store.create_task("Valid")
        with self.assertRaises(ValueError):
            self.store.update_status(task["id"], "execute_shell")

    def test_persists_across_instances(self):
        task = self.store.create_task("Persistent")
        second_store = TaskStore(self.store.path)
        self.assertEqual(second_store.get_task(task["id"])["title"], "Persistent")

    def test_claim_requires_assignment_and_persists_lease(self):
        task = self.store.create_task("Queued work")
        self.assertIsNone(self.store.claim_next("worker-1"))
        self.store.assign_agent(task["id"], "research")
        claimed = self.store.claim_next("worker-1", lease_seconds=30)
        self.assertEqual(claimed["id"], task["id"])
        self.assertEqual(claimed["status"], "running")
        self.assertEqual(claimed["lease_owner"], "worker-1")
        self.assertEqual(claimed["attempts"], 1)
        self.assertIsNotNone(claimed["lease_expires_at"])
        self.assertEqual(TaskStore(self.store.path).get_task(task["id"])["lease_owner"], "worker-1")

    def test_only_lease_owner_can_heartbeat_or_finish(self):
        task = self.store.create_task("Owned work")
        self.store.assign_agent(task["id"], "research")
        claimed = self.store.claim_next("worker-a", lease_seconds=30)
        self.assertIsNone(self.store.heartbeat(task["id"], "worker-b"))
        self.assertIsNone(self.store.finish(task["id"], "worker-b", True))
        self.assertIsNotNone(self.store.heartbeat(task["id"], "worker-a"))
        finished = self.store.finish(task["id"], "worker-a", True)
        self.assertEqual(finished["status"], "completed")
        self.assertIsNone(finished["lease_owner"])

    def test_failed_attempt_requeues_until_max_attempts(self):
        task = self.store.create_task("Retry work")
        self.store.assign_agent(task["id"], "research")
        first = self.store.claim_next("worker-a", max_attempts=2)
        retry = self.store.finish(task["id"], "worker-a", False, "temporary")
        self.assertEqual(retry["status"], "queued")
        second = self.store.claim_next("worker-b", max_attempts=2)
        self.assertEqual(second["attempts"], 2)
        final = self.store.finish(task["id"], "worker-b", False, "still broken")
        self.assertEqual(final["status"], "failed")
        self.assertEqual(final["last_error"], "still broken")

    def test_expired_lease_is_recovered_on_next_claim(self):
        task = self.store.create_task("Recover work")
        self.store.assign_agent(task["id"], "research")
        claimed = self.store.claim_next("worker-a", lease_seconds=1)
        with self.store._lock:
            rows = self.store._read_all()
            rows[0]["lease_expires_at"] = "2000-01-01T00:00:00+00:00"
            self.store._write_all(rows)
        recovered = self.store.claim_next("worker-b", max_attempts=3)
        self.assertEqual(recovered["id"], task["id"])
        self.assertEqual(recovered["attempts"], 2)
        self.assertEqual(recovered["lease_owner"], "worker-b")

    def test_expired_lease_fails_after_attempt_limit(self):
        task = self.store.create_task("Exhaust work")
        self.store.assign_agent(task["id"], "research")
        self.store.claim_next("worker-a", max_attempts=1)
        with self.store._lock:
            rows = self.store._read_all()
            rows[0]["lease_expires_at"] = "2000-01-01T00:00:00+00:00"
            self.store._write_all(rows)
        self.assertIsNone(self.store.claim_next("worker-b", max_attempts=1))
        current = self.store.get_task(task["id"])
        self.assertEqual(current["status"], "failed")
        self.assertEqual(current["last_error"], "worker_lease_expired_max_attempts")

    def test_rejects_invalid_lease_parameters(self):
        with self.assertRaises(ValueError):
            self.store.claim_next("worker", lease_seconds=0)
        with self.assertRaises(ValueError):
            self.store.claim_next("worker", max_attempts=99)

    def test_refuses_to_overwrite_corrupt_store(self):
        self.store.path.parent.mkdir(parents=True, exist_ok=True)
        self.store.path.write_text("{broken", encoding="utf-8")
        with self.assertRaises(RuntimeError):
            self.store.create_task("Do not erase existing data")


if __name__ == "__main__":
    unittest.main()
