import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.agents.registry import AgentRegistry
from src.deployment.mcp_agent_worker import build_supervisor
from src.jobs.supervisor import WorkerSupervisor
from src.mausbot.control import MausBotRegistry


SERVER = """#!/usr/bin/env python3
import json, sys
for line in sys.stdin:
    msg = json.loads(line)
    if msg.get("method") == "initialize":
        result = {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}}, "serverInfo": {"name": "fake", "version": "1"}}
    elif msg.get("method") == "tools/list":
        result = {"tools": [{"name": "run_task", "inputSchema": {"type": "object", "properties": {"prompt": {"type": "string"}}}}]}
    elif msg.get("method") == "tools/call":
        result = {"content": [{"type": "text", "text": "done"}]}
    else:
        continue
    if "id" in msg:
        print(json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": result}), flush=True)
"""


class MCPAgentWorkerFactoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / "data"
        self.server = Path(self.temp.name) / "mcp-agent"
        self.server.write_text(SERVER, encoding="utf-8")
        self.server.chmod(0o755)

    def tearDown(self):
        self.temp.cleanup()

    def env(self):
        return {
            "MAUSBOT_MCP_AGENT_ENABLED": "1",
            "SAQLAIN_ACTOR_ID": "user:alice",
            "SAQLAIN_DATA_DIR": str(self.root),
            "MAUSBOT_MCP_AGENT_ID": "mcp_research",
            "MAUSBOT_MCP_AGENT_NAME": "Research MCP Agent",
            "MAUSBOT_MCP_AGENT_ROLE": "Research agent",
            "MAUSBOT_MCP_SERVER_COMMAND": str(self.server),
            "MAUSBOT_MCP_SERVER_ARGS_JSON": "[]",
            "MAUSBOT_MCP_TOOL_NAME": "run_task",
            "MAUSBOT_MCP_CAPABILITIES_JSON": '["general","research"]',
            "SAQLAIN_WORKER_LEASE_SECONDS": "60",
        }

    def test_builds_tenant_scoped_mcp_worker(self):
        with patch.dict(os.environ, self.env(), clear=True):
            supervisor = build_supervisor()
        self.assertIsInstance(supervisor, WorkerSupervisor)
        self.assertEqual(supervisor.worker.owner_id, "user:alice")
        agents = AgentRegistry(self.root / "agents.json")
        row = next(x for x in agents.list_agents(owner_id="user:alice") if x["id"] == "mcp_research")
        self.assertEqual(row["protocol"], "mcp-stdio")
        self.assertEqual(row["state"], "configured")
        registry = MausBotRegistry(self.root / "mausbot-registry.json")
        item = next(x for x in registry.list_agents(owner_id="user:alice") if x["id"] == "mcp_research")
        self.assertTrue(item["requires_approval"])

    def test_disabled_by_default(self):
        with patch.dict(os.environ, {"MAUSBOT_MCP_AGENT_ENABLED": "0"}, clear=True):
            with self.assertRaises(ValueError):
                build_supervisor()

    def test_requires_agent_and_tool_configuration(self):
        values = self.env()
        values.pop("MAUSBOT_MCP_TOOL_NAME")
        with patch.dict(os.environ, values, clear=True):
            with self.assertRaises(ValueError):
                build_supervisor()


if __name__ == "__main__":
    unittest.main()
