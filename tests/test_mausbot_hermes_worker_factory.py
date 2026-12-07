import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.agents.registry import AgentRegistry
from src.deployment.hermes_worker import build_supervisor
from src.jobs.supervisor import WorkerSupervisor
from src.mausbot.control import MausBotRegistry


class HermesWorkerFactoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / "data"
        self.workspace = Path(self.temp.name) / "project"
        self.workspace.mkdir()
        self.executable = Path(self.temp.name) / "hermes"
        self.executable.write_text("#!/usr/bin/env python3\nimport sys\nprint(sys.stdin.read())\n", encoding="utf-8")
        self.executable.chmod(0o755)

    def tearDown(self):
        self.temp.cleanup()

    def env(self):
        return {
            "MAUSBOT_HERMES_ENABLED": "1",
            "SAQLAIN_ACTOR_ID": "user:alice",
            "SAQLAIN_DATA_DIR": str(self.root),
            "MAUSBOT_HERMES_WORKSPACE_DIR": str(self.workspace),
            "MAUSBOT_HERMES_EXECUTABLE": str(self.executable),
            "MAUSBOT_HERMES_PROVIDER": "lmstudio",
            "MAUSBOT_HERMES_MODEL": "qwen-local",
            "SAQLAIN_WORKER_LEASE_SECONDS": "60",
        }

    def test_builds_tenant_scoped_hermes_worker(self):
        with patch.dict(os.environ, self.env(), clear=True):
            supervisor = build_supervisor()
        self.assertIsInstance(supervisor, WorkerSupervisor)
        self.assertEqual(supervisor.worker.owner_id, "user:alice")
        agents = AgentRegistry(self.root / "agents.json")
        self.assertEqual(
            next(x for x in agents.list_agents(owner_id="user:alice") if x["id"] == "hermes")["state"],
            "configured",
        )
        registry = MausBotRegistry(self.root / "mausbot-registry.json")
        agent = next(x for x in registry.list_agents(owner_id="user:alice") if x["id"] == "hermes")
        self.assertTrue(agent["requires_approval"])
        self.assertFalse(any(x["id"] == "hermes-local" for x in registry.list_models(owner_id="user:alice")))

    def test_disabled_by_default(self):
        with patch.dict(os.environ, {"MAUSBOT_HERMES_ENABLED": "0"}, clear=True):
            with self.assertRaises(ValueError):
                build_supervisor()

    def test_requires_explicit_local_model_and_workspace(self):
        values = self.env()
        values.pop("MAUSBOT_HERMES_MODEL")
        with patch.dict(os.environ, values, clear=True):
            with self.assertRaises(ValueError):
                build_supervisor()


if __name__ == "__main__":
    unittest.main()
