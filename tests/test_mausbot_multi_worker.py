import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.deployment.mausbot_multi_worker import build_supervisor
from src.agents.registry import AgentRegistry
from src.mausbot.control import MausBotRegistry


class MausBotMultiWorkerTests(unittest.TestCase):
    def test_one_worker_registers_and_hosts_multiple_enabled_agents(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            workspace = root / "trusted-project"
            workspace.mkdir()
            env = {
                "SAQLAIN_ACTOR_ID": "user:alice",
                "SAQLAIN_DATA_DIR": str(root / "data"),
                "SAQLAIN_WORKER_LEASE_SECONDS": "120",
                "SAQLAIN_WORKER_IDLE_POLL_SECONDS": "0.1",
                "MAUSBOT_OPENCODE_ENABLED": "1",
                "MAUSBOT_OPENCODE_WORKSPACE_DIR": str(workspace),
                "MAUSBOT_OPENCODE_MODEL_JSON": json.dumps({"providerID": "ollama", "modelID": "qwen-coder"}),
                "MAUSBOT_MCP_AGENT_ENABLED": "1",
                "MAUSBOT_MCP_AGENT_ID": "mcp_research",
                "MAUSBOT_MCP_AGENT_NAME": "Research MCP",
                "MAUSBOT_MCP_AGENT_ROLE": "Research specialist",
                "MAUSBOT_MCP_SERVER_COMMAND": sys.executable,
                "MAUSBOT_MCP_SERVER_ARGS_JSON": "[]",
                "MAUSBOT_MCP_TOOL_NAME": "run_task",
                "MAUSBOT_MCP_CAPABILITIES_JSON": '["research","general"]',
            }
            with patch.dict(os.environ, env, clear=True):
                supervisor = build_supervisor()
            self.assertEqual(set(supervisor.worker.adapters), {"opencode", "mcp_research"})
            self.assertEqual(supervisor.worker.owner_id, "user:alice")
            agents = AgentRegistry(root / "data" / "agents.json")
            rows = agents.list_agents(owner_id="user:alice")
            self.assertEqual({row["id"] for row in rows}, {"opencode", "mcp_research"})
            self.assertTrue(all(row["state"] == "configured" for row in rows))
            self.assertEqual(agents.list_agents(owner_id="user:bob"), [])
            registry = MausBotRegistry(root / "data" / "mausbot-registry.json")
            configured = registry.list_agents(owner_id="user:alice")
            self.assertEqual({row["id"] for row in configured}, {"opencode", "mcp_research"})
            self.assertTrue(all(row["requires_approval"] for row in configured))

    def test_worker_factory_fails_closed_when_no_agent_is_enabled(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.dict(os.environ, {
                "SAQLAIN_ACTOR_ID": "user:alice",
                "SAQLAIN_DATA_DIR": str(Path(directory) / "data"),
            }, clear=True):
                with self.assertRaisesRegex(ValueError, "No MausBot agents are enabled"):
                    build_supervisor()

    def test_mcp_agent_requires_trusted_command_and_complete_configuration(self):
        with tempfile.TemporaryDirectory() as directory:
            env = {
                "SAQLAIN_ACTOR_ID": "user:alice",
                "SAQLAIN_DATA_DIR": str(Path(directory) / "data"),
                "MAUSBOT_MCP_AGENT_ENABLED": "1",
                "MAUSBOT_MCP_AGENT_ID": "mcp_research",
                "MAUSBOT_MCP_AGENT_NAME": "Research MCP",
                "MAUSBOT_MCP_TOOL_NAME": "run_task",
            }
            with patch.dict(os.environ, env, clear=True):
                with self.assertRaisesRegex(ValueError, "MAUSBOT_MCP_SERVER_COMMAND is required"):
                    build_supervisor()


if __name__ == "__main__":
    unittest.main()
