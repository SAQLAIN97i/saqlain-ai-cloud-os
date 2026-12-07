import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.agents.registry import AgentRegistry
from src.deployment.openclaw_worker import build_supervisor
from src.jobs.supervisor import WorkerSupervisor
from src.mausbot.control import MausBotRegistry


class OpenClawWorkerFactoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / "data"

    def tearDown(self):
        self.temp.cleanup()

    def env(self):
        return {
            "MAUSBOT_OPENCLAW_ENABLED": "1",
            "SAQLAIN_ACTOR_ID": "user:alice",
            "SAQLAIN_DATA_DIR": str(self.root),
            "MAUSBOT_OPENCLAW_API_TOKEN": "test-token",
            "MAUSBOT_OPENCLAW_BASE_URL": "http://127.0.0.1:18789/v1",
            "MAUSBOT_OPENCLAW_AGENT_ID": "mausbot",
            "MAUSBOT_OPENCLAW_MODEL": "openclaw/mausbot",
            "SAQLAIN_WORKER_LEASE_SECONDS": "60",
        }

    def test_builds_tenant_scoped_openclaw_worker(self):
        with patch.dict(os.environ, self.env(), clear=True):
            supervisor = build_supervisor()
        self.assertIsInstance(supervisor, WorkerSupervisor)
        self.assertEqual(supervisor.worker.owner_id, "user:alice")
        agents = AgentRegistry(self.root / "agents.json")
        agent = next(x for x in agents.list_agents(owner_id="user:alice") if x["id"] == "openclaw")
        self.assertEqual(agent["state"], "configured")
        registry = MausBotRegistry(self.root / "mausbot-registry.json")
        row = next(x for x in registry.list_agents(owner_id="user:alice") if x["id"] == "openclaw")
        self.assertTrue(row["requires_approval"])

    def test_disabled_by_default(self):
        with patch.dict(os.environ, {"MAUSBOT_OPENCLAW_ENABLED": "0"}, clear=True):
            with self.assertRaises(ValueError):
                build_supervisor()

    def test_requires_gateway_token(self):
        values = self.env()
        values.pop("MAUSBOT_OPENCLAW_API_TOKEN")
        with patch.dict(os.environ, values, clear=True):
            with self.assertRaises(ValueError):
                build_supervisor()


if __name__ == "__main__":
    unittest.main()
