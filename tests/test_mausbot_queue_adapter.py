import tempfile
import unittest
from pathlib import Path

from src.approvals.store import ApprovalStore
from src.mausbot.opencode import OpenCodeHTTPAdapter
from src.mausbot.queue_adapter import OpenCodeQueueAdapter


class FakeOpenCode(OpenCodeHTTPAdapter):
    def __init__(self, workspace, result=None):
        super().__init__("http://127.0.0.1:4096", workspace, http_open=lambda *a, **k: None)
        self.result = result or {"provider": "opencode", "text": "Done"}
        self.calls = 0

    def execute(self, payload, context):
        self.calls += 1
        return self.result


class OpenCodeQueueAdapterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.workspace = self.root / "project"
        self.workspace.mkdir()
        self.approvals = ApprovalStore(self.root / "approvals.json")
        self.fake = FakeOpenCode(self.workspace)
        self.adapter = OpenCodeQueueAdapter(
            self.fake, self.approvals, lease_seconds=60,
            heartbeat_interval_seconds=0.1,
        )

    def tearDown(self):
        self.temp.cleanup()

    def approved_payload(self, owner="user:alice", task_id="task-123"):
        summary = f"Execute task {task_id} with agent opencode"
        approval = self.approvals.create(
            "execute_task", summary, owner, owner_id=owner,
        )
        self.approvals.decide(approval["id"], "approved", owner, owner_id=owner)
        return {
            "task_id": task_id, "approval_id": approval["id"],
            "__job_owner_id": owner, "title": "Review repository",
        }

    def test_requires_approved_owner_bound_token_before_agent_call(self):
        payload = {
            "task_id": "task-123", "__job_owner_id": "user:alice",
            "approval_id": "missing", "title": "Review",
        }
        with self.assertRaises(PermissionError):
            self.adapter.execute(payload, lambda: True)
        self.assertEqual(self.fake.calls, 0)

    def test_consumes_exact_approval_once_and_runs_agent(self):
        payload = self.approved_payload()
        result = self.adapter.execute(payload, lambda: True)
        self.assertEqual(result["text"], "Done")
        self.assertEqual(self.fake.calls, 1)
        with self.assertRaises(PermissionError):
            self.adapter.execute(payload, lambda: True)
        self.assertEqual(self.fake.calls, 1)

    def test_owner_mismatch_cannot_consume_another_tenants_approval(self):
        payload = self.approved_payload(owner="user:alice")
        payload["__job_owner_id"] = "user:bob"
        with self.assertRaises(PermissionError):
            self.adapter.execute(payload, lambda: True)
        self.assertEqual(self.fake.calls, 0)

    def test_lease_loss_during_execution_fails_job(self):
        import time

        class SlowOpenCode(FakeOpenCode):
            def execute(self, payload, context):
                self.calls += 1
                time.sleep(0.25)
                return {"text": "too late"}

        fake = SlowOpenCode(self.workspace)
        adapter = OpenCodeQueueAdapter(
            fake, self.approvals, lease_seconds=60,
            heartbeat_interval_seconds=0.1,
        )
        payload = self.approved_payload(task_id="task-456")
        heartbeats = iter([False])
        with self.assertRaises(RuntimeError):
            adapter.execute(payload, lambda: next(heartbeats, False))
        self.assertEqual(fake.calls, 1)

    def test_rejects_invalid_lease_configuration(self):
        with self.assertRaises(ValueError):
            OpenCodeQueueAdapter(self.fake, self.approvals, lease_seconds=10)


if __name__ == "__main__":
    unittest.main()
