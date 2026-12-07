import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.agents.registry import AgentRegistry
from src.deployment.openhands_worker import build_supervisor
from src.jobs.supervisor import WorkerSupervisor
from src.mausbot.control import MausBotRegistry


class OpenHandsWorkerFactoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / "data"
        self.workspace = Path(self.temp.name) / "project"
        self.workspace.mkdir()
        self.executable = Path(self.temp.name) / "openhands"
        self.executable.write_text("#!/usr/bin/env python3\nprint('openhands')\n", encoding="utf-8")
        self.executable.chmod(0o755)

    def tearDown(self):
        self.temp.cleanup()

    def env(self):
        return {
            "MAUSBOT_OPENHANDS_ENABLED": "1",
            "SAQLAIN_ACTOR_ID": "user:alice",
            "SAQLAIN_DATA_DIR": str(self.root),
            "MAUSBOT_OPENHANDS_WORKSPACE_DIR": str(self.workspace),
            "MAUSBOT_OPENHANDS_EXECUTABLE": str(self.executable),
            "MAUSBOT_OPENHANDS_MODEL": "qwen-coder",
            "MAUSBOT_OPENHANDS_BASE_URL": "http://127.0.0.1:8000/v1",
            "SAQLAIN_WORKER_LEASE_SECONDS": "60",
        }

    def test_builds_tenant_scoped_openhands_worker(self):
        with patch.dict(os.environ, self.env(), clear=True):
            supervisor = build_supervisor()
        self.assertIsInstance(supervisor, WorkerSupervisor)
        self.assertEqual(supervisor.worker.owner_id, "user:alice")
        agents = AgentRegistry(self.root / "agents.json")
        agent = next(x for x in agents.list_agents(owner_id="user:alice") if x["id"] == "openhands")
        self.assertEqual(agent["state"], "configured")
        registry = MausBotRegistry(self.root / "mausbot-registry.json")
        row = next(x for x in registry.list_agents(owner_id="user:alice") if x["id"] == "openhands")
        self.assertTrue(row["requires_approval"])

    def test_disabled_by_default(self):
        with patch.dict(os.environ, {"MAUSBOT_OPENHANDS_ENABLED": "0"}, clear=True):
            with self.assertRaises(ValueError):
                build_supervisor()

    def test_requires_workspace_and_model(self):
        values = self.env()
        values.pop("MAUSBOT_OPENHANDS_MODEL")
        with patch.dict(os.environ, values, clear=True):
            with self.assertRaises(ValueError):
                build_supervisor()


if __name__ == "__main__":
    unittest.main()
