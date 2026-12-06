import tempfile
import unittest
from pathlib import Path

from src.approvals.store import ApprovalStore
from src.mausbot.aider import AiderCLIAdapter
from src.mausbot.queue_adapter import AiderQueueAdapter


class AiderCLIAdapterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.workspace = self.root / "project"
        self.workspace.mkdir()
        self.executable = self.root / "fake-aider"
        self.executable.write_text(
            "#!/usr/bin/env python3\n"
            "import os, sys\n"
            "args = sys.argv[1:]\n"
            "path = args[args.index('--message-file') + 1]\n"
            "prompt = open(path, encoding='utf-8').read()\n"
            "assert '--yes-always' not in args\n"
            "assert '--no-auto-commits' in args\n"
            "print('AIDER:' + prompt + ':' + os.environ.get('AIDER_OPENAI_API_KEY', ''))\n",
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
        return AiderCLIAdapter(**values)

    def test_runs_one_shot_without_auto_commits_or_yes_always(self):
        result = self.adapter().execute({"prompt": "Review the code"}, {})
        self.assertEqual(result["provider"], "aider")
        self.assertIn("AIDER:Review the code:local-secret", result["text"])

    def test_rejects_public_or_remote_model_endpoints(self):
        with self.assertRaises(ValueError):
            self.adapter(base_url="https://api.example/v1")
        with self.assertRaises(ValueError):
            self.adapter(base_url="http://192.168.1.4:8000/v1")

    def test_accepts_trusted_in_network_llama_model_endpoint(self):
        adapter = self.adapter(base_url="http://llama:8080/v1")
        self.assertEqual(adapter.base_url, "http://llama:8080/v1")

    def test_rejects_invalid_prompt_and_output_overflow(self):
        with self.assertRaises(ValueError):
            self.adapter().execute({"prompt": ""}, {})
        loud = self.root / "loud-aider"
        loud.write_text("#!/usr/bin/env python3\nprint('x' * 4096)\n", encoding="utf-8")
        loud.chmod(0o755)
        with self.assertRaises(RuntimeError):
            self.adapter(executable=str(loud), max_output_bytes=1024).execute({"prompt": "hello"}, {})


class AiderQueueAdapterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.workspace = self.root / "project"
        self.workspace.mkdir()
        self.executable = self.root / "fake-aider"
        self.executable.write_text("#!/usr/bin/env python3\nprint('done')\n", encoding="utf-8")
        self.executable.chmod(0o755)
        self.approvals = ApprovalStore(self.root / "approvals.json")
        self.agent = AiderCLIAdapter(
            self.workspace, "local-coder", "http://127.0.0.1:8000/v1",
            executable=str(self.executable), timeout_seconds=10,
        )
        self.queue_adapter = AiderQueueAdapter(
            self.agent, self.approvals, lease_seconds=60,
            heartbeat_interval_seconds=0.1,
        )

    def tearDown(self):
        self.temp.cleanup()

    def test_requires_and_consumes_exact_aider_approval(self):
        task_id = "aider-task"
        approval = self.approvals.create(
            "execute_task", f"Execute task {task_id} with agent aider",
            "user:alice", owner_id="user:alice",
        )
        self.approvals.decide(approval["id"], "approved", "user:alice", owner_id="user:alice")
        payload = {
            "task_id": task_id, "approval_id": approval["id"],
            "__job_owner_id": "user:alice", "prompt": "Review",
        }
        result = self.queue_adapter.execute(payload, lambda: True)
        self.assertEqual(result["provider"], "aider")
        with self.assertRaises(PermissionError):
            self.queue_adapter.execute(payload, lambda: True)


if __name__ == "__main__":
    unittest.main()
