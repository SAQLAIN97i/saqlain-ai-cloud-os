import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mcp import Client

from src.tasks.mcp_server import server


class TaskMcpServerTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.store_path = str(Path(self.temp_dir.name) / "tasks.json")
        self.env_patch = patch.dict(os.environ, {"TASK_STORE_PATH": self.store_path})
        self.env_patch.start()

    def tearDown(self):
        self.env_patch.stop()
        self.temp_dir.cleanup()

    def run_async(self, coro):
        return asyncio.run(coro)

    def test_exposes_only_four_task_tools(self):
        async def scenario():
            async with Client(server) as client:
                result = await client.list_tools()
                return {tool.name for tool in result.tools}
        names = self.run_async(scenario())
        self.assertEqual(names, {
            "list_workspace_tasks",
            "get_workspace_task",
            "create_workspace_task",
            "update_workspace_task_status",
        })

    def test_create_list_get_and_update(self):
        async def scenario():
            async with Client(server) as client:
                created = await client.call_tool("create_workspace_task", {
                    "title": "Prepare research", "description": "Collect sources"
                })
                created_data = json.loads(created.content[0].text)
                task_id = created_data["task"]["id"]
                listed = await client.call_tool("list_workspace_tasks", {})
                list_data = json.loads(listed.content[0].text)
                fetched = await client.call_tool("get_workspace_task", {"task_id": task_id})
                fetched_data = json.loads(fetched.content[0].text)
                updated = await client.call_tool("update_workspace_task_status", {
                    "task_id": task_id, "status": "running"
                })
                updated_data = json.loads(updated.content[0].text)
                return created_data, list_data, fetched_data, updated_data
        created, listed, fetched, updated = self.run_async(scenario())
        self.assertEqual(created["task"]["title"], "Prepare research")
        self.assertEqual(len(listed["tasks"]), 1)
        self.assertEqual(fetched["task"]["id"], created["task"]["id"])
        self.assertEqual(updated["task"]["status"], "running")

    def test_rejects_invalid_status_without_mutating_task(self):
        async def scenario():
            async with Client(server) as client:
                created = await client.call_tool("create_workspace_task", {"title": "Safe task"})
                task_id = json.loads(created.content[0].text)["task"]["id"]
                invalid = await client.call_tool("update_workspace_task_status", {
                    "task_id": task_id, "status": "run_shell"
                })
                current = await client.call_tool("get_workspace_task", {"task_id": task_id})
                return json.loads(invalid.content[0].text), json.loads(current.content[0].text)
        invalid, current = self.run_async(scenario())
        self.assertEqual(invalid["error"], "invalid_status")
        self.assertEqual(current["task"]["status"], "queued")


if __name__ == "__main__":
    unittest.main()
