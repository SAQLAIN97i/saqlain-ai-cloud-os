import io
import json
import tempfile
import unittest
from pathlib import Path

from src.approvals.store import ApprovalStore
from src.mausbot.openclaw import OpenClawHTTPAdapter
from src.mausbot.queue_adapter import OpenClawQueueAdapter


class FakeResponse:
    def __init__(self, payload):
        self.stream = io.BytesIO(payload)
    def read(self, size=-1):
        return self.stream.read(size)
    def __enter__(self):
        return self
    def __exit__(self, *args):
        self.stream.close()


class OpenClawHTTPAdapterTests(unittest.TestCase):
    def setUp(self):
        self.requests = []
        def http_open(request, timeout=None):
            self.requests.append((request, timeout))
            body = json.dumps({
                "choices": [{"message": {"role": "assistant", "content": "Task completed."}}],
            }).encode()
            return FakeResponse(body)
        self.http_open = http_open

    def adapter(self, **kwargs):
        values = {
            "base_url": "http://127.0.0.1:18789/v1",
            "api_token": "operator-secret",
            "agent_id": "research",
            "model": "openclaw/research",
            "http_open": self.http_open,
        }
        values.update(kwargs)
        return OpenClawHTTPAdapter(**values)

    def test_routes_to_configured_agent_and_owner_scoped_session(self):
        result = self.adapter().execute({
            "task_id": "task-123", "__job_owner_id": "user:alice",
            "prompt": "Research this project",
        })
        self.assertEqual(result["text"], "Task completed.")
        request, timeout = self.requests[0]
        self.assertEqual(request.full_url, "http://127.0.0.1:18789/v1/chat/completions")
        self.assertEqual(request.get_header("Authorization"), "Bearer operator-secret")
        self.assertEqual(request.get_header("X-openclaw-agent-id"), "research")
        body = json.loads(request.data.decode())
        self.assertEqual(body["model"], "openclaw/research")
        self.assertEqual(body["user"], result["session_key"])
        self.assertTrue(result["session_key"].startswith("mausbot:"))

    def test_session_isolation_between_owners(self):
        adapter = self.adapter()
        a = adapter.execute({"task_id": "same-task", "__job_owner_id": "user:alice", "prompt": "hi"})
        b = adapter.execute({"task_id": "same-task", "__job_owner_id": "user:bob", "prompt": "hi"})
        self.assertNotEqual(a["session_key"], b["session_key"])

    def test_rejects_remote_endpoint_and_invalid_agent(self):
        with self.assertRaises(ValueError):
            self.adapter(base_url="https://gateway.example/v1")
        with self.assertRaises(ValueError):
            self.adapter(base_url="http://192.168.1.10:18789/v1")
        with self.assertRaises(ValueError):
            self.adapter(agent_id="../main")

    def test_rejects_missing_owner_or_task(self):
        with self.assertRaises(ValueError):
            self.adapter().execute({"task_id": "task-1", "prompt": "hi"})
        with self.assertRaises(ValueError):
            self.adapter().execute({"__job_owner_id": "user:alice", "prompt": "hi"})

    def test_rejects_invalid_response(self):
        def invalid(request, timeout=None):
            return FakeResponse(b"{}")
        with self.assertRaises(RuntimeError):
            self.adapter(http_open=invalid).execute({
                "task_id": "task-1", "__job_owner_id": "user:alice", "prompt": "hi",
            })


class OpenClawQueueAdapterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.approvals = ApprovalStore(Path(self.temp.name) / "approvals.json")
        self.adapter = OpenClawHTTPAdapter(
            "http://127.0.0.1:18789/v1", "token", agent_id="mausbot",
            http_open=lambda request, timeout=None: FakeResponse(
                json.dumps({"choices": [{"message": {"content": "done"}}]}).encode()
            ),
        )
        self.queue_adapter = OpenClawQueueAdapter(
            self.adapter, self.approvals, lease_seconds=60,
            heartbeat_interval_seconds=0.1,
        )

    def tearDown(self):
        self.temp.cleanup()

    def test_requires_exact_openclaw_approval(self):
        task_id = "openclaw-task"
        approval = self.approvals.create(
            "execute_task", f"Execute task {task_id} with agent openclaw",
            "user:alice", owner_id="user:alice",
        )
        self.approvals.decide(approval["id"], "approved", "user:alice", owner_id="user:alice")
        result = self.queue_adapter.execute({
            "task_id": task_id, "approval_id": approval["id"],
            "__job_owner_id": "user:alice", "prompt": "Summarize this repo",
        }, lambda: True)
        self.assertEqual(result["provider"], "openclaw")
        with self.assertRaises(PermissionError):
            self.queue_adapter.execute({
                "task_id": task_id, "approval_id": approval["id"],
                "__job_owner_id": "user:alice", "prompt": "Summarize this repo",
            }, lambda: True)


if __name__ == "__main__":
    unittest.main()
