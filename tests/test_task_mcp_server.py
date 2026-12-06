import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mcp import Client

from src.agents.registry import AgentRegistry
from src.tasks.store import TaskStore
from src.tasks import mcp_server
from src.tasks.mcp_server import server


class TaskMcpServerTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        root = Path(self.temp_dir.name)
        self.env_patch = patch.dict(os.environ, {
            "TASK_STORE_PATH": str(root / "tasks.json"),
            "AGENT_REGISTRY_PATH": str(root / "agents.json"),
            "APPROVAL_STORE_PATH": str(root / "approvals.json"),
            "JOB_QUEUE_PATH": str(root / "jobs.sqlite3"),
            "SAQLAIN_ACTOR_ID": "test:user",
            "MEMORY_STORE_PATH": str(root / "memory.json"),
            "WORKSPACE_FILES_ROOT": str(root / "workspace-files"),
            "VIDEO_PROJECTS_PATH": str(root / "video-projects.json"),
            "MEDIA_ASSETS_ROOT": str(root / "media-assets"),
        })
        self.env_patch.start()

    def tearDown(self):
        self.env_patch.stop()
        self.temp_dir.cleanup()

    def run_async(self, coro):
        return asyncio.run(coro)

    def test_exposes_scoped_workspace_tools(self):
        async def scenario():
            async with Client(server) as client:
                result = await client.list_tools()
                return {tool.name for tool in result.tools}
        self.assertEqual(self.run_async(scenario()), {
            "list_workspace_tasks", "get_workspace_task",
            "create_workspace_task", "update_workspace_task_status",
            "list_workspace_agents", "create_approval_request",
            "list_pending_approval_requests", "enqueue_assigned_workspace_task",
            "list_workspace_jobs", "save_workspace_memory", "search_workspace_memory",
            "list_workspace_memories", "delete_workspace_memory", "save_workspace_file",
            "list_workspace_files", "read_workspace_file", "delete_workspace_file",
            "browser_navigate", "browser_read_page", "browser_click", "browser_fill",
            "inspect_project_file", "propose_project_edit",
            "create_video_project", "list_video_projects", "get_video_project",
            "upload_media_asset", "list_media_assets", "read_media_asset", "delete_media_asset",
            "queue_video_render", "list_render_outputs",
            "list_multimodal_providers", "analyze_image_asset",
            "transcribe_audio_asset", "understand_audio_asset", "analyze_video_asset",
            "create_voice_profile", "list_voice_profiles", "delete_voice_profile",
            "update_video_project", "queue_storyboard_scene_image_generation",
        })

    def test_task_lifecycle_tools(self):
        async def scenario():
            async with Client(server) as client:
                created = await client.call_tool("create_workspace_task", {
                    "title": "Prepare research", "description": "Collect sources"
                })
                data = json.loads(created.content[0].text)
                task_id = data["task"]["id"]
                listed = await client.call_tool("list_workspace_tasks", {})
                fetched = await client.call_tool("get_workspace_task", {"task_id": task_id})
                updated = await client.call_tool("update_workspace_task_status", {
                    "task_id": task_id, "status": "running"
                })
                return data, json.loads(listed.content[0].text), json.loads(fetched.content[0].text), json.loads(updated.content[0].text)
        created, listed, fetched, updated = self.run_async(scenario())
        self.assertEqual(created["task"]["title"], "Prepare research")
        self.assertEqual(len(listed["tasks"]), 1)
        self.assertEqual(fetched["task"]["id"], created["task"]["id"])
        self.assertEqual(updated["task"]["status"], "running")

    def test_agent_listing_is_read_only_and_empty_initially(self):
        async def scenario():
            async with Client(server) as client:
                result = await client.call_tool("list_workspace_agents", {})
                return json.loads(result.content[0].text)
        self.assertEqual(self.run_async(scenario()), {"agents": []})

    def test_approval_request_can_be_created_and_listed_but_not_decided_in_mcp(self):
        async def scenario():
            async with Client(server) as client:
                created = await client.call_tool("create_approval_request", {
                    "action": "publish_video", "summary": "Publish final export",
                                    })
                listed = await client.call_tool("list_pending_approval_requests", {})
                tools = await client.list_tools()
                return (json.loads(created.content[0].text),
                        json.loads(listed.content[0].text),
                        {tool.name for tool in tools.tools})
        created, listed, names = self.run_async(scenario())
        self.assertEqual(created["approval"]["status"], "pending")
        self.assertEqual(listed["approvals"][0]["id"], created["approval"]["id"])
        self.assertNotIn("decide_approval", names)

    def test_mcp_can_enqueue_assigned_task_and_list_job(self):
        root = Path(self.temp_dir.name)
        tasks = TaskStore(root / "tasks.json")
        agents = AgentRegistry(root / "agents.json")
        agents.register("research", "Research Agent", "Research", owner_id="test:user")
        agents.update_state("research", "configured")
        task = tasks.create_task("Research with MCP", owner_id="test:user")
        tasks.assign_agent(task["id"], "research")

        async def scenario():
            async with Client(server) as client:
                enqueued = await client.call_tool("enqueue_assigned_workspace_task", {"task_id": task["id"]})
                listed = await client.call_tool("list_workspace_jobs", {})
                return json.loads(enqueued.content[0].text), json.loads(listed.content[0].text)
        enqueued, listed = self.run_async(scenario())
        self.assertEqual(enqueued["job"]["task_id"], task["id"])
        self.assertEqual(len(listed["jobs"]), 1)

    def test_mcp_tools_are_scoped_to_server_actor(self):
        root = Path(self.temp_dir.name)
        tasks = TaskStore(root / "tasks.json")
        tasks.create_task("Alice task", owner_id="user:alice")
        tasks.create_task("Bob task", owner_id="user:bob")
        tasks.create_task("Test actor task", owner_id="test:user")

        async def scenario():
            async with Client(server) as client:
                listed = await client.call_tool("list_workspace_tasks", {})
                created = await client.call_tool("create_workspace_task", {"title": "Test actor task"})
                approval = await client.call_tool("create_approval_request", {
                    "action": "publish", "summary": "Actor-owned approval"
                })
                approvals = await client.call_tool("list_pending_approval_requests", {})
                return (json.loads(listed.content[0].text),
                        json.loads(created.content[0].text),
                        json.loads(approval.content[0].text),
                        json.loads(approvals.content[0].text))
        listed, created, approval, approvals = self.run_async(scenario())
        self.assertEqual([row["owner_id"] for row in listed["tasks"]], ["test:user"])
        self.assertEqual(created["task"]["owner_id"], "test:user")
        self.assertEqual(approval["approval"]["owner_id"], "test:user")
        self.assertEqual(approval["approval"]["requested_by"], "test:user")
        self.assertEqual([row["owner_id"] for row in approvals["approvals"]], ["test:user"])

    def test_memory_tools_persist_and_scope_to_actor(self):
        async def scenario():
            async with Client(server) as client:
                saved = await client.call_tool("save_workspace_memory", {
                    "title": "Architecture", "content": "Hermes orchestrates specialist agents",
                    "category": "project"
                })
                memory = json.loads(saved.content[0].text)["memory"]
                searched = await client.call_tool("search_workspace_memory", {"query": "Hermes"})
                listed = await client.call_tool("list_workspace_memories", {})
                deleted = await client.call_tool("delete_workspace_memory", {"memory_id": memory["id"]})
                return memory, json.loads(searched.content[0].text), json.loads(listed.content[0].text), json.loads(deleted.content[0].text)
        memory, searched, listed, deleted = self.run_async(scenario())
        self.assertEqual(memory["owner_id"], "test:user")
        self.assertEqual(searched["memories"][0]["id"], memory["id"])
        self.assertEqual(listed["memories"][0]["id"], memory["id"])
        self.assertTrue(deleted["deleted"])

    def test_workspace_file_tools_are_owner_scoped(self):
        async def scenario():
            async with Client(server) as client:
                saved = await client.call_tool("save_workspace_file", {
                    "filename": "plan.md", "content": "# Private plan"
                })
                record = json.loads(saved.content[0].text)["file"]
                listed = await client.call_tool("list_workspace_files", {})
                read = await client.call_tool("read_workspace_file", {"file_id": record["id"]})
                deleted = await client.call_tool("delete_workspace_file", {"file_id": record["id"]})
                missing = await client.call_tool("read_workspace_file", {"file_id": record["id"]})
                return (record, json.loads(listed.content[0].text),
                        json.loads(read.content[0].text), json.loads(deleted.content[0].text),
                        json.loads(missing.content[0].text))
        record, listed, read, deleted, missing = self.run_async(scenario())
        self.assertEqual(record["owner_id"], "test:user")
        self.assertEqual(listed["files"][0]["id"], record["id"])
        self.assertEqual(read["content"], "# Private plan")
        self.assertTrue(deleted["deleted"])
        self.assertEqual(missing["error"], "file_not_found")

    def test_media_asset_mcp_tools_are_owner_scoped(self):
        async def scenario():
            async with Client(server) as client:
                uploaded = await client.call_tool("upload_media_asset", {
                    "filename": "scene.png", "mime_type": "image/png",
                    "content_base64": "iVBORw0KGgp0ZXN0"
                })
                asset = json.loads(uploaded.content[0].text)["asset"]
                listed = await client.call_tool("list_media_assets", {})
                read = await client.call_tool("read_media_asset", {"asset_id": asset["id"]})
                return asset, json.loads(listed.content[0].text), json.loads(read.content[0].text)
        asset, listed, read = self.run_async(scenario())
        self.assertEqual(asset["owner_id"], "test:user")
        self.assertEqual(listed["assets"][0]["id"], asset["id"])
        self.assertEqual(read["asset"]["id"], asset["id"])

    def test_video_project_mcp_tools_are_owner_scoped(self):
        async def scenario():
            async with Client(server) as client:
                created = await client.call_tool("create_video_project", {
                    "title": "Test short", "aspect_ratio": "9:16",
                    "scenes_json": '[{"narration":"Hello","visual_prompt":"A sunrise","duration_seconds":3}]'
                })
                project = json.loads(created.content[0].text)["project"]
                listed = await client.call_tool("list_video_projects", {})
                fetched = await client.call_tool("get_video_project", {"project_id": project["id"]})
                return project, json.loads(listed.content[0].text), json.loads(fetched.content[0].text)
        project, listed, fetched = self.run_async(scenario())
        self.assertEqual(project["owner_id"], "test:user")
        self.assertEqual(listed["projects"][0]["id"], project["id"])
        self.assertEqual(fetched["project"]["id"], project["id"])


    def test_render_queue_and_output_listing_are_owner_scoped(self):
        root = Path(self.temp_dir.name)
        from src.video.projects import VideoProjectStore
        store = VideoProjectStore(root / "video-projects.json")
        project = store.create("test:user", "Queued clip", "9:16", [
            {"narration": "Hello", "duration_seconds": 3}
        ])

        async def scenario():
            async with Client(server) as client:
                queued = await client.call_tool("queue_video_render", {
                    "project_id": project["id"], "budget_json": '{"preset":"draft"}'
                })
                listed = await client.call_tool("list_render_outputs", {})
                invalid = await client.call_tool("queue_video_render", {
                    "project_id": project["id"], "budget_json": '{"fps":120}'
                })
                return (json.loads(queued.content[0].text),
                        json.loads(listed.content[0].text),
                        json.loads(invalid.content[0].text))
        queued, listed, invalid = self.run_async(scenario())
        self.assertEqual(queued["job"]["status"], "queued")
        self.assertEqual(queued["job"]["owner_id"], "test:user")
        self.assertEqual(listed, {"outputs": []})
        self.assertIn("error", invalid)

    def test_coding_tools_fail_closed_without_workspace(self):
        async def scenario():
            async with Client(server) as client:
                result = await client.call_tool("inspect_project_file", {"path": "README.md"})
                return json.loads(result.content[0].text)
        self.assertEqual(self.run_async(scenario()), {"error": "coding_workspace_unavailable"})

    def test_browser_tools_fail_closed_without_runtime(self):
        async def scenario():
            async with Client(server) as client:
                result = await client.call_tool("browser_read_page", {})
                return json.loads(result.content[0].text)
        self.assertEqual(self.run_async(scenario()), {"error": "browser_runtime_unavailable"})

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



    def test_mcp_store_defaults_follow_shared_absolute_data_root(self):
        with tempfile.TemporaryDirectory() as temp:
            with patch.dict(os.environ, {"SAQLAIN_DATA_DIR": temp}, clear=False):
                self.assertEqual(
                    mcp_server._path("UNSET_STORE_PATH", "voice-library.json"),
                    str(Path(temp) / "voice-library.json"),
                )
            with patch.dict(os.environ, {"TASK_STORE_PATH": "relative/tasks.json"}, clear=False):
                with self.assertRaises(ValueError):
                    mcp_server._path("TASK_STORE_PATH", "tasks.json")

if __name__ == "__main__":
    unittest.main()
