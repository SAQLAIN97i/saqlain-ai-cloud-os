import json
import tempfile
import unittest
from pathlib import Path

from src.approvals.store import ApprovalStore
from src.mausbot.mcp_agent import MCPToolAgentAdapter
from src.mausbot.queue_adapter import MCPAgentQueueAdapter


SERVER = """#!/usr/bin/env python3
import json, sys
for line in sys.stdin:
    msg = json.loads(line)
    method = msg.get("method")
    if method == "initialize":
        result = {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}}, "serverInfo": {"name": "fake-agent", "version": "1"}}
    elif method == "tools/list":
        result = {"tools": [{"name": "run_task", "inputSchema": {"type": "object", "properties": {"prompt": {"type": "string"}}, "required": ["prompt"]}}]}
    elif method == "tools/call":
        prompt = msg["params"]["arguments"]["prompt"]
        result = {"content": [{"type": "text", "text": "MCP:" + prompt}]}
    elif method == "notifications/initialized":
        continue
    else:
        result = {}
    if "id" in msg:
        print(json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": result}), flush=True)
"""


class MCPToolAgentAdapterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.server = self.root / "fake-mcp-agent"
        self.server.write_text(SERVER, encoding="utf-8")
        self.server.chmod(0o755)

    def tearDown(self):
        self.temp.cleanup()

    def adapter(self, **kwargs):
        values = {
            "command": str(self.server), "args": [], "tool_name": "run_task",
            "prompt_argument": "prompt", "timeout_seconds": 10,
        }
        values.update(kwargs)
        return MCPToolAgentAdapter(**values)

    def test_initializes_discovers_tool_and_calls_it(self):
        result = self.adapter().execute({"prompt": "Research this repo"}, {})
        self.assertEqual(result["provider"], "mcp-stdio")
        self.assertEqual(result["text"], "MCP:Research this repo")

    def test_rejects_invalid_server_arguments(self):
        with self.assertRaises(ValueError):
            self.adapter(args="--unsafe")
        with self.assertRaises(ValueError):
            self.adapter(tool_name="../run")
        with self.assertRaises(ValueError):
            self.adapter(prompt_argument="bad-name")

    def test_rejects_missing_prompt(self):
        with self.assertRaises(ValueError):
            self.adapter().execute({"prompt": ""}, {})

    def test_rejects_missing_configured_tool(self):
        script = SERVER.replace('"run_task"', '"different_tool"')
        self.server.write_text(script, encoding="utf-8")
        with self.assertRaises(RuntimeError):
            self.adapter().execute({"prompt": "hello"}, {})


class MCPAgentQueueAdapterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.server = root / "fake-mcp-agent"
        self.server.write_text(SERVER, encoding="utf-8")
        self.server.chmod(0o755)
        self.approvals = ApprovalStore(root / "approvals.json")
        adapter = MCPToolAgentAdapter(str(self.server), [], "run_task", timeout_seconds=10)
        self.queue_adapter = MCPAgentQueueAdapter(
            adapter, self.approvals, "mcp_custom", lease_seconds=60,
            heartbeat_interval_seconds=0.1,
        )

    def tearDown(self):
        self.temp.cleanup()

    def test_requires_and_consumes_owner_bound_approval(self):
        task_id = "mcp-task"
        approval = self.approvals.create(
            "execute_task", f"Execute task {task_id} with agent mcp_custom",
            "user:alice", owner_id="user:alice",
        )
        self.approvals.decide(approval["id"], "approved", "user:alice", owner_id="user:alice")
        payload = {
            "task_id": task_id, "approval_id": approval["id"],
            "__job_owner_id": "user:alice", "prompt": "Summarize this repository",
        }
        result = self.queue_adapter.execute(payload, lambda: True)
        self.assertEqual(result["provider"], "mcp-stdio")
        with self.assertRaises(PermissionError):
            self.queue_adapter.execute(payload, lambda: True)


if __name__ == "__main__":
    unittest.main()
