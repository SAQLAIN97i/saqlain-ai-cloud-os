import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.agents.registry import AgentRegistry
from src.deployment.mausbot_worker import build_supervisor
from src.jobs.supervisor import WorkerSupervisor
from src.mausbot.control import MausBotRegistry


class MausBotWorkerFactoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / "data"
        self.workspace = Path(self.temp.name) / "project"
        self.workspace.mkdir()

    def tearDown(self):
        self.temp.cleanup()

    def env(self):
        return {
            "MAUSBOT_OPENCODE_ENABLED": "1",
            "SAQLAIN_ACTOR_ID": "user:alice",
            "SAQLAIN_DATA_DIR": str(self.root),
            "MAUSBOT_OPENCODE_WORKSPACE_DIR": str(self.workspace),
            "MAUSBOT_OPENCODE_BASE_URL": "http://127.0.0.1:4096",
            "MAUSBOT_OPENCODE_MODEL_JSON": '{"providerID":"ollama","modelID":"qwen-coder"}',
            "SAQLAIN_WORKER_LEASE_SECONDS": "60",
            "MAUSBOT_OPENCODE_TIMEOUT_SECONDS": "30",
        }

    def test_builds_dedicated_actor_scoped_worker_and_registers_opencode(self):
        with patch.dict(os.environ, self.env(), clear=True):
            supervisor = build_supervisor()
        self.assertIsInstance(supervisor, WorkerSupervisor)
        agents = AgentRegistry(self.root / "agents.json")
        row = next(x for x in agents.list_agents(owner_id="user:alice") if x["id"] == "opencode")
        self.assertEqual(row["state"], "configured")
        registry = MausBotRegistry(self.root / "mausbot-registry.json")
        row = next(x for x in registry.list_agents(owner_id="user:alice") if x["id"] == "opencode")
        self.assertTrue(row["requires_approval"])
        self.assertEqual(row["endpoint"], "http://127.0.0.1:4096")
        model = next(x for x in registry.list_models(owner_id="user:alice") if x["id"] == "opencode-local")
        self.assertEqual(model["data_policy"], "local")
        self.assertEqual(model["provider"], "ollama")

    def test_rejects_remote_model_provider_by_default(self):
        values = self.env()
        values["MAUSBOT_OPENCODE_MODEL_JSON"] = '{"providerID":"openai","modelID":"remote-model"}'
        with patch.dict(os.environ, values, clear=True):
            with self.assertRaises(ValueError):
                build_supervisor()

    def test_worker_is_disabled_by_default(self):
        with patch.dict(os.environ, {"MAUSBOT_OPENCODE_ENABLED": "0"}, clear=True):
            with self.assertRaises(ValueError):
                build_supervisor()

    def test_requires_explicit_trusted_workspace(self):
        values = self.env()
        values.pop("MAUSBOT_OPENCODE_WORKSPACE_DIR")
        with patch.dict(os.environ, values, clear=True):
            with self.assertRaises(ValueError):
                build_supervisor()


if __name__ == "__main__":
    unittest.main()
