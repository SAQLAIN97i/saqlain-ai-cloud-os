import tempfile
import threading
import unittest
from pathlib import Path

from src.jobs.sqlite_queue import SQLiteJobQueue


class SQLiteJobQueueTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "jobs.sqlite3"
        self.queue = SQLiteJobQueue(self.path)

    def tearDown(self):
        self.temp.cleanup()

    def test_enqueue_and_persist_across_instances(self):
        job = self.queue.enqueue("task-1", "research", {"prompt": "Find sources"})
        reopened = SQLiteJobQueue(self.path)
        self.assertEqual(reopened.get(job["id"])["payload"]["prompt"], "Find sources")
        self.assertEqual(reopened.get(job["id"])["status"], "queued")

    def test_claim_heartbeat_and_finish_owner_guard(self):
        job = self.queue.enqueue("task-1", "research", {"work": "x"})
        claimed = self.queue.claim_next("worker-a", 30)
        self.assertEqual(claimed["id"], job["id"])
        self.assertEqual(claimed["attempts"], 1)
        self.assertIsNone(self.queue.heartbeat(job["id"], "worker-b"))
        self.assertIsNone(self.queue.finish(job["id"], "worker-b", True))
        self.assertIsNotNone(self.queue.heartbeat(job["id"], "worker-a"))
        done = self.queue.finish(job["id"], "worker-a", True)
        self.assertEqual(done["status"], "completed")

    def test_failed_attempt_retries_then_fails(self):
        job = self.queue.enqueue("task-1", "coding", {}, max_attempts=2)
        self.queue.claim_next("worker-a")
        first = self.queue.finish(job["id"], "worker-a", False, "temporary")
        self.assertEqual(first["status"], "queued")
        second = self.queue.claim_next("worker-b")
        self.assertEqual(second["attempts"], 2)
        final = self.queue.finish(job["id"], "worker-b", False, "failed again")
        self.assertEqual(final["status"], "failed")

    def test_expired_lease_is_recovered_on_claim(self):
        job = self.queue.enqueue("task-1", "browser", {})
        self.queue.claim_next("worker-a", 1)
        with self.queue._connect() as db:
            db.execute("UPDATE jobs SET lease_expires_at='2000-01-01T00:00:00+00:00' WHERE id=?", (job["id"],))
        recovered = self.queue.claim_next("worker-b")
        self.assertEqual(recovered["id"], job["id"])
        self.assertEqual(recovered["attempts"], 2)

    def test_expired_lease_exhausts_attempts(self):
        job = self.queue.enqueue("task-1", "browser", {}, max_attempts=1)
        self.queue.claim_next("worker-a", 1)
        with self.queue._connect() as db:
            db.execute("UPDATE jobs SET lease_expires_at='2000-01-01T00:00:00+00:00' WHERE id=?", (job["id"],))
        self.assertIsNone(self.queue.claim_next("worker-b"))
        self.assertEqual(self.queue.get(job["id"])["status"], "failed")

    def test_concurrent_workers_never_claim_same_job(self):
        self.queue.enqueue("task-1", "research", {})
        barrier = threading.Barrier(3)
        results = []
        lock = threading.Lock()

        def claim(worker):
            local_queue = SQLiteJobQueue(self.path)
            barrier.wait()
            result = local_queue.claim_next(worker, 30)
            with lock:
                results.append(result)

        threads = [threading.Thread(target=claim, args=(f"worker-{i}",)) for i in range(2)]
        for thread in threads:
            thread.start()
        barrier.wait()
        for thread in threads:
            thread.join(timeout=5)
        claimed = [item for item in results if item is not None]
        self.assertEqual(len(claimed), 1)


    def test_claim_filters_by_injected_agent_ids(self):
        coding = self.queue.enqueue("task-coding", "coding", {"x": 1})
        research = self.queue.enqueue("task-research", "research", {"x": 2})
        claimed = self.queue.claim_next("research-worker", 30, agent_ids={"research"})
        self.assertEqual(claimed["id"], research["id"])
        self.assertEqual(self.queue.get(coding["id"])["status"], "queued")
        self.assertEqual(self.queue.get(coding["id"])["attempts"], 0)

    def test_empty_agent_filter_claims_nothing(self):
        job = self.queue.enqueue("task-1", "research", {})
        self.assertIsNone(self.queue.claim_next("worker", agent_ids=set()))
        self.assertEqual(self.queue.get(job["id"])["attempts"], 0)

    def test_cancel_only_queued_job(self):
        job = self.queue.enqueue("task-1", "research", {})
        cancelled = self.queue.cancel(job["id"])
        self.assertEqual(cancelled["status"], "cancelled")
        self.assertIsNone(self.queue.claim_next("worker"))

    def test_monitoring_snapshot_counts_and_redacts_payload(self):
        self.queue.enqueue("task-1", "research", {"private": "do-not-return"})
        snapshot = self.queue.monitoring_snapshot()
        self.assertEqual(snapshot["counts"]["queued"], 1)
        self.assertEqual(snapshot["total"], 1)
        self.assertEqual(snapshot["recent"][0]["task_id"], "task-1")
        self.assertNotIn("payload", snapshot["recent"][0])
        self.assertNotIn("private", str(snapshot))

    def test_job_records_and_monitoring_are_scoped_by_owner(self):
        alice = self.queue.enqueue("task-alice", "research", {"secret": "alice"}, owner_id="user:alice")
        bob = self.queue.enqueue("task-bob", "coding", {"secret": "bob"}, owner_id="user:bob")

        self.assertEqual([row["id"] for row in self.queue.list_jobs(owner_id="user:alice")], [alice["id"]])
        self.assertEqual([row["id"] for row in self.queue.list_jobs(owner_id="user:bob")], [bob["id"]])
        self.assertIsNone(self.queue.get(alice["id"], owner_id="user:bob"))
        self.assertEqual(self.queue.get(alice["id"], owner_id="user:alice")["id"], alice["id"])

        snapshot = self.queue.monitoring_snapshot(owner_id="user:alice")
        self.assertEqual(snapshot["total"], 1)
        self.assertEqual(snapshot["recent"][0]["id"], alice["id"])
        self.assertNotIn("bob", str(snapshot))

    def test_existing_database_rows_migrate_to_legacy_owner(self):
        with self.queue._connect() as db:
            db.execute("ALTER TABLE jobs RENAME TO jobs_new")
            db.execute("""CREATE TABLE jobs (
                id TEXT PRIMARY KEY, task_id TEXT NOT NULL, agent_id TEXT NOT NULL,
                payload_json TEXT NOT NULL, status TEXT NOT NULL, attempts INTEGER NOT NULL,
                max_attempts INTEGER NOT NULL, lease_owner TEXT, lease_expires_at TEXT,
                last_error TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")
            db.execute("DROP TABLE jobs_new")
        migrated = SQLiteJobQueue(self.path)
        row = migrated.enqueue("legacy-check", "research", {})
        self.assertEqual(row["owner_id"], "system:legacy")

    def test_rejects_invalid_inputs(self):
        with self.assertRaises(ValueError):
            self.queue.enqueue("task", "agent", [],)
        with self.assertRaises(ValueError):
            self.queue.claim_next("worker", 0)
        with self.assertRaises(ValueError):
            self.queue.enqueue("task", "agent", {}, max_attempts=99)


    def test_same_task_id_is_isolated_between_owners(self):
        alice = self.queue.enqueue("shared-task", "research", {"secret": "alice"}, owner_id="alice")
        bob = self.queue.enqueue("shared-task", "coding", {"secret": "bob"}, owner_id="bob")
        self.assertNotEqual(alice["id"], bob["id"])
        self.assertEqual(alice["owner_id"], "alice")
        self.assertEqual(bob["owner_id"], "bob")
        self.assertIsNone(self.queue.get(alice["id"], owner_id="bob"))
        self.assertEqual(self.queue.get(bob["id"], owner_id="bob")["payload"], {"secret": "bob"})

    def test_duplicate_active_task_is_idempotent_within_owner(self):
        first = self.queue.enqueue("same-owner-task", "research", {"v": 1}, owner_id="alice")
        second = self.queue.enqueue("same-owner-task", "coding", {"v": 2}, owner_id="alice")
        self.assertEqual(first["id"], second["id"])
        self.assertEqual(second["payload"], {"v": 1})


    def test_claim_is_scoped_to_owner_when_requested(self):
        self.queue.enqueue("same-task", "research", {"owner": "alice"}, owner_id="alice")
        bob = self.queue.enqueue("same-task", "research", {"owner": "bob"}, owner_id="bob")
        claimed = self.queue.claim_next("bob-worker", 30, owner_id="bob")
        self.assertEqual(claimed["id"], bob["id"])
        self.assertEqual(claimed["owner_id"], "bob")
        self.assertEqual(self.queue.list_jobs(status="queued", owner_id="alice")[0]["attempts"], 0)

    def test_claim_rejects_invalid_owner_filter(self):
        with self.assertRaises(ValueError):
            self.queue.claim_next("worker", owner_id="")

    def test_successful_result_is_durable_and_owner_scoped(self):
        job = self.queue.enqueue("result-task", "research", {}, owner_id="alice")
        self.queue.claim_next("worker", owner_id="alice")
        completed = self.queue.finish(job["id"], "worker", True, result={"answer": "saved"})
        self.assertEqual(completed["result"], {"answer": "saved"})
        reopened = SQLiteJobQueue(self.path)
        self.assertEqual(reopened.get(job["id"], owner_id="alice")["result"], {"answer": "saved"})
        self.assertIsNone(reopened.get(job["id"], owner_id="bob"))

    def test_result_rejects_non_json_values(self):
        job = self.queue.enqueue("bad-result", "research", {})
        self.queue.claim_next("worker")
        with self.assertRaises(ValueError):
            self.queue.finish(job["id"], "worker", True, result={"bad": object()})



    def test_owner_scoped_claim_does_not_recover_another_owners_lease(self):
        bob = self.queue.enqueue("bob-running", "research", {}, owner_id="bob")
        self.queue.claim_next("bob-worker", 30, owner_id="bob")
        with self.queue._connect() as db:
            db.execute(
                "UPDATE jobs SET lease_expires_at='2000-01-01T00:00:00+00:00' WHERE id=?",
                (bob["id"],),
            )
        alice = self.queue.enqueue("alice-ready", "research", {}, owner_id="alice")
        claimed = self.queue.claim_next("alice-worker", 30, owner_id="alice")
        self.assertEqual(claimed["id"], alice["id"])
        self.assertEqual(self.queue.get(bob["id"], owner_id="bob")["status"], "running")



if __name__ == "__main__":
    unittest.main()
