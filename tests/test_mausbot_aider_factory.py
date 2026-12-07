import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.agents.registry import AgentRegistry
from src.deployment.aider_worker import build_supervisor
from src.jobs.supervisor import WorkerSupervisor
from src.mausbot.control import MausBotRegistry


class AiderWorkerFactoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / "data"
        self.workspace = Path(self.temp.name) / "project"
        self.workspace.mkdir()
        self.executable = Path(self.temp.name) / "aider"
        self.executable.write_text("#!/usr/bin/env python3\nprint('aider')\n", encoding="utf-8")
        self.executable.chmod(0o755)

    def tearDown(self):
        self.temp.cleanup()

    def env(self):
        return {
            "MAUSBOT_AIDER_ENABLED": "1",
            "SAQLAIN_ACTOR_ID": "user:alice",
            "SAQLAIN_DATA_DIR": str(self.root),
            "MAUSBOT_AIDER_WORKSPACE_DIR": str(self.workspace),
            "MAUSBOT_AIDER_EXECUTABLE": str(self.executable),
            "MAUSBOT_AIDER_MODEL": "qwen-coder",
            "MAUSBOT_AIDER_BASE_URL": "http://127.0.0.1:8000/v1",
            "SAQLAIN_WORKER_LEASE_SECONDS": "60",
        }

    def test_builds_tenant_scoped_aider_worker(self):
        with patch.dict(os.environ, self.env(), clear=True):
            supervisor = build_supervisor()
        self.assertIsInstance(supervisor, WorkerSupervisor)
        self.assertEqual(supervisor.worker.owner_id, "user:alice")
        agents = AgentRegistry(self.root / "agents.json")
        agent = next(x for x in agents.list_agents(owner_id="user:alice") if x["id"] == "aider")
        self.assertEqual(agent["state"], "configured")
        registry = MausBotRegistry(self.root / "mausbot-registry.json")
        row = next(x for x in registry.list_agents(owner_id="user:alice") if x["id"] == "aider")
        self.assertTrue(row["requires_approval"])

    def test_disabled_by_default(self):
        with patch.dict(os.environ, {"MAUSBOT_AIDER_ENABLED": "0"}, clear=True):
            with self.assertRaises(ValueError):
                build_supervisor()

    def test_requires_workspace_and_model(self):
        values = self.env()
        values.pop("MAUSBOT_AIDER_MODEL")
        with patch.dict(os.environ, values, clear=True):
            with self.assertRaises(ValueError):
                build_supervisor()


if __name__ == "__main__":
    unittest.main()
