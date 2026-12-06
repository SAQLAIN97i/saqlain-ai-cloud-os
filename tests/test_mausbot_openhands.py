import tempfile
import unittest
from pathlib import Path

from src.approvals.store import ApprovalStore
from src.mausbot.openhands import OpenHandsCLIAdapter
from src.mausbot.queue_adapter import OpenHandsQueueAdapter


class OpenHandsCLIAdapterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.workspace = self.root / "project"
        self.workspace.mkdir()
        self.executable = self.root / "fake-openhands"
        self.executable.write_text(
            "#!/usr/bin/env python3\n"
            "import os, sys\n"
            "assert '--headless' in sys.argv\n"
            "assert '--override-with-envs' in sys.argv\n"
            "idx = sys.argv.index('-t')\n"
            "print('OPENHANDS:' + sys.argv[idx + 1] + ':' + os.environ['LLM_MODEL'] + ':' + os.environ['LLM_BASE_URL'])\n",
            encoding="utf-8",
        )
        self.executable.chmod(0o755)

    def tearDown(self):
        self.temp.cleanup()

    def adapter(self, **kwargs):
        values = {
            "workspace_dir": self.workspace, "model": "Qwen/Qwen3-Coder",
            "base_url": "http://127.0.0.1:8000/v1",
            "executable": str(self.executable), "api_key": "local-secret",
            "timeout_seconds": 10,
        }
        values.update(kwargs)
        return OpenHandsCLIAdapter(**values)

    def test_runs_headless_with_explicit_local_model_environment(self):
        result = self.adapter().execute({"prompt": "Fix the tests"}, {})
        self.assertEqual(result["provider"], "openhands")
        self.assertIn("OPENHANDS:Fix the tests:Qwen/Qwen3-Coder:http://127.0.0.1:8000/v1", result["text"])

    def test_rejects_public_or_remote_model_endpoint(self):
        with self.assertRaises(ValueError):
            self.adapter(base_url="https://api.example/v1")
        with self.assertRaises(ValueError):
            self.adapter(base_url="http://192.168.1.4:8000/v1")

    def test_rejects_invalid_prompt(self):
        with self.assertRaises(ValueError):
            self.adapter().execute({"prompt": ""}, {})


class OpenHandsQueueAdapterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        workspace = root / "project"
        workspace.mkdir()
        executable = root / "openhands"
        executable.write_text("#!/usr/bin/env python3\nprint('completed')\n", encoding="utf-8")
        executable.chmod(0o755)
        self.approvals = ApprovalStore(root / "approvals.json")
        self.adapter = OpenHandsCLIAdapter(
            workspace, "local-coder", "http://127.0.0.1:8000/v1",
            executable=str(executable), timeout_seconds=10,
        )
        self.queue_adapter = OpenHandsQueueAdapter(
            self.adapter, self.approvals, lease_seconds=60,
            heartbeat_interval_seconds=0.1,
        )

    def tearDown(self):
        self.temp.cleanup()

    def test_requires_and_consumes_exact_openhands_approval(self):
        task_id = "openhands-task"
        approval = self.approvals.create(
            "execute_task", f"Execute task {task_id} with agent openhands",
            "user:alice", owner_id="user:alice",
        )
        self.approvals.decide(approval["id"], "approved", "user:alice", owner_id="user:alice")
        payload = {
            "task_id": task_id, "approval_id": approval["id"],
            "__job_owner_id": "user:alice", "prompt": "Review the code",
        }
        result = self.queue_adapter.execute(payload, lambda: True)
        self.assertEqual(result["provider"], "openhands")
        with self.assertRaises(PermissionError):
            self.queue_adapter.execute(payload, lambda: True)


if __name__ == "__main__":
    unittest.main()
