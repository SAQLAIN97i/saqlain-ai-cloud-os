import os
import tempfile
import unittest
from pathlib import Path

from src.approvals.store import ApprovalStore
from src.mausbot.hermes import HermesCLIAdapter
from src.mausbot.queue_adapter import HermesQueueAdapter


class HermesCLIAdapterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.workspace = self.root / "project"
        self.workspace.mkdir()
        self.executable = self.root / "fake-hermes"
        self.executable.write_text(
            "#!/usr/bin/env python3\n"
            "import sys\n"
            "prompt = sys.stdin.read()\n"
            "if '--yolo' in sys.argv: sys.exit(9)\n"
            "print('HERMES:' + prompt)\n",
            encoding="utf-8",
        )
        self.executable.chmod(0o755)

    def tearDown(self):
        self.temp.cleanup()

    def adapter(self, **kwargs):
        values = {
            "workspace_dir": self.workspace,
            "model": "local-model",
            "executable": str(self.executable),
            "provider": "lmstudio",
            "toolsets": ["terminal", "web"],
            "timeout_seconds": 10,
            "env_allowlist": (),
        }
        values.update(kwargs)
        return HermesCLIAdapter(**values)

    def test_runs_hermes_non_interactively_without_yolo_or_shell(self):
        adapter = self.adapter()
        result = adapter.execute({"prompt": "Review this project"}, {"owner_id": "alice"})
        self.assertEqual(result["provider"], "hermes")
        self.assertEqual(result["text"], "HERMES:Review this project")
        self.assertEqual(result["model"], "local-model")

    def test_rejects_remote_provider_and_non_loopback_custom_endpoint(self):
        with self.assertRaises(ValueError):
            self.adapter(provider="openrouter")
        with self.assertRaises(ValueError):
            self.adapter(provider="custom", base_url="https://models.example/v1")
        with self.assertRaises(ValueError):
            self.adapter(provider="custom", base_url="http://192.168.1.2:8000/v1")


    def test_accepts_trusted_in_network_llama_model_endpoint(self):
        adapter = self.adapter(provider="custom", base_url="http://llama:8080/v1")
        self.assertEqual(adapter.base_url, "http://llama:8080/v1")
        self.assertIn("http://llama:8080/v1", adapter._command())

    def test_rejects_missing_workspace_and_invalid_prompt(self):
        with self.assertRaises(ValueError):
            HermesCLIAdapter(self.root / "missing", "local-model", executable=str(self.executable))
        with self.assertRaises(ValueError):
            self.adapter().execute({"prompt": ""}, {})

    def test_rejects_output_overflow(self):
        script = self.root / "loud-hermes"
        script.write_text("#!/usr/bin/env python3\nprint('x' * 4096)\n", encoding="utf-8")
        script.chmod(0o755)
        with self.assertRaises(RuntimeError):
            self.adapter(executable=str(script), max_output_bytes=1024).execute({"prompt": "hello"}, {})

    def test_enforces_timeout(self):
        script = self.root / "slow-hermes"
        script.write_text("#!/usr/bin/env python3\nimport time\ntime.sleep(5)\n", encoding="utf-8")
        script.chmod(0o755)
        with self.assertRaises(RuntimeError):
            self.adapter(executable=str(script), timeout_seconds=1).execute({"prompt": "hello"}, {})


class HermesQueueAdapterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.workspace = self.root / "project"
        self.workspace.mkdir()
        self.executable = self.root / "fake-hermes"
        self.executable.write_text("#!/usr/bin/env python3\nimport sys\nprint(sys.stdin.read())\n", encoding="utf-8")
        self.executable.chmod(0o755)
        self.approvals = ApprovalStore(self.root / "approvals.json")
        self.agent = HermesCLIAdapter(
            self.workspace, "local-model", executable=str(self.executable),
            env_allowlist=(), timeout_seconds=10,
        )
        self.adapter = HermesQueueAdapter(self.agent, self.approvals, lease_seconds=60,
                                           heartbeat_interval_seconds=0.1)

    def tearDown(self):
        self.temp.cleanup()

    def payload(self):
        task_id = "task-hermes-1"
        summary = f"Execute task {task_id} with agent hermes"
        approval = self.approvals.create("execute_task", summary, "user:alice", owner_id="user:alice")
        self.approvals.decide(approval["id"], "approved", "user:alice", owner_id="user:alice")
        return {"task_id": task_id, "approval_id": approval["id"],
                "__job_owner_id": "user:alice", "prompt": "Do the task"}

    def test_requires_and_consumes_exact_owner_bound_approval(self):
        payload = self.payload()
        result = self.adapter.execute(payload, lambda: True)
        self.assertEqual(result["text"], "Do the task")
        with self.assertRaises(PermissionError):
            self.adapter.execute(payload, lambda: True)

    def test_rejects_missing_approval_before_invoking_hermes(self):
        with self.assertRaises(PermissionError):
            self.adapter.execute({"task_id": "task", "__job_owner_id": "user:alice"}, lambda: True)


if __name__ == "__main__":
    unittest.main()
