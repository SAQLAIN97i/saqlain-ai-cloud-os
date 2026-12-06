import tempfile
import unittest
from pathlib import Path

from src.agents.registry import AgentRegistry
from src.approvals.store import ApprovalStore
from src.jobs.sqlite_queue import SQLiteJobQueue
from src.jobs.worker import Worker
from src.mausbot.control import MausBotCoordinator, MausBotRegistry, SQLitePlanStore
from src.tasks.store import TaskStore
from src.telegram.mausbot_handler import MausBotTelegramHandler


class FakeModel:
    def complete(self, messages, **kwargs):
        return {"text": "Local model reply", "model": "fake-local"}


class FakeWorkerAdapter:
    def execute(self, payload, heartbeat):
        return {"ok": True, "task_id": payload["task_id"]}


class MausBotTelegramHandlerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.registry = MausBotRegistry(root / "mausbot.json")
        self.tasks = TaskStore(root / "tasks.json")
        self.agents = AgentRegistry(root / "agents.json")
        self.queue = SQLiteJobQueue(root / "jobs.sqlite3")
        self.approvals = ApprovalStore(root / "approvals.json")
        self.plans = SQLitePlanStore(root / "mausbot-plans.sqlite3")
        self.coordinator = MausBotCoordinator(
            self.registry, model_adapters={"qwen-local": FakeModel()}, plan_store=self.plans,
        )
        self.registry.register_agent(
            "hermes", "Hermes Agent", "hermes", "cli_adapter",
            ["general", "coding", "tools"], owner_id="user:alice",
            state="configured", requires_approval=True,
        )
        self.registry.register_agent(
            "aider", "Aider", "aider", "cli_adapter",
            ["coding", "code_review"], owner_id="user:alice",
            state="configured", requires_approval=True,
        )
        self.registry.register_model(
            "qwen-local", "vllm", "Qwen/Qwen3-8B", ["general"],
            owner_id="user:alice", endpoint="http://127.0.0.1:8000/v1",
        )
        self.agents.register("hermes", "Hermes", "Agent", "hermes-cli", owner_id="user:alice")
        self.agents.update_state("hermes", "configured", owner_id="user:alice")
        self.agents.register("aider", "Aider", "Coding agent", "aider-cli", owner_id="user:alice")
        self.agents.update_state("aider", "configured", owner_id="user:alice")
        self.handler = MausBotTelegramHandler(
            self.coordinator, self.registry, self.tasks, self.agents,
            self.queue, self.approvals, {12345: "user:alice"},
        )

    def tearDown(self):
        self.temp.cleanup()

    def update(self, text, user_id=12345):
        return {"message": {
            "from": {"id": user_id}, "chat": {"id": 999, "type": "private"},
            "text": text,
        }}

    def test_help_and_allowlist(self):
        reply = self.handler.handle_update(self.update("/help"))
        self.assertEqual(reply["chat_id"], 999)
        self.assertIn("/approve", reply["text"])
        self.assertIsNone(self.handler.handle_update(self.update("/help", user_id=555)))

    def test_ignores_group_chats(self):
        update = self.update("/help")
        update["message"]["chat"]["type"] = "group"
        self.assertIsNone(self.handler.handle_update(update))

    def test_local_chat_uses_registered_model(self):
        reply = self.handler.handle_update(self.update("/chat Hello"))
        self.assertEqual(reply["text"], "Local model reply")

    def test_task_requires_approval_then_enqueues(self):
        created = self.handler.handle_update(self.update("/task Research this project"))
        self.assertIn("Task created:", created["text"])
        task_id = created["text"].split("Task created: ", 1)[1].splitlines()[0]
        approval_id = created["text"].split("Approval required: ", 1)[1].splitlines()[0]
        pending = self.approvals.get(approval_id, owner_id="user:alice")
        self.assertEqual(pending["status"], "pending")
        self.assertEqual(pending["summary"], f"Execute task {task_id} with agent hermes")

        approved = self.handler.handle_update(self.update(f"/approve {approval_id}"))
        self.assertIn("Approved:", approved["text"])
        queued = self.handler.handle_update(self.update(f"/enqueue {task_id} {approval_id}"))
        self.assertIn("Queued task", queued["text"])
        jobs = self.queue.list_jobs(owner_id="user:alice")
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0]["payload"]["approval_id"], approval_id)
        plan_id = self.approvals.get(approval_id, owner_id="user:alice")["metadata"]["mausbot_plan_id"]
        self.assertEqual(jobs[0]["payload"]["mausbot_plan_id"], plan_id)
        self.assertEqual(self.plans.get(plan_id, "user:alice")["store_status"], "planned")
        duplicate = self.handler.handle_update(self.update(f"/enqueue {task_id} {approval_id}"))
        self.assertIn("already queued or running", duplicate["text"])

        worker = Worker(
            self.queue, self.agents, {"hermes": FakeWorkerAdapter()}, "telegram-handler-test",
            lease_seconds=60, tasks=self.tasks, mausbot_plan_store=self.plans,
        )
        completed = worker.run_once()
        self.assertEqual(completed["job"]["status"], "completed")
        self.assertEqual(self.plans.get(plan_id, "user:alice")["store_status"], "completed")
        self.assertEqual(self.tasks.get_task(task_id, owner_id="user:alice")["status"], "completed")

    def test_code_dispatch_selects_aider_and_requires_approval(self):
        reply = self.handler.handle_update(self.update("/code Refactor this module"))
        self.assertIn("Agent: aider", reply["text"])
        self.assertIn("Approval required:", reply["text"])

    def test_openclaw_command_creates_approval(self):
        self.registry.register_agent(
            "openclaw", "OpenClaw", "openclaw-http", "openai_compatible_http",
            ["general", "research"], owner_id="user:alice",
            state="configured", requires_approval=True,
        )
        self.agents.register("openclaw", "OpenClaw", "General agent", "openclaw-gateway", owner_id="user:alice")
        self.agents.update_state("openclaw", "configured", owner_id="user:alice")
        reply = self.handler.handle_update(self.update("/openclaw Research this subject"))
        self.assertIn("Agent: openclaw", reply["text"])
        self.assertIn("Approval required:", reply["text"])

    def test_openhands_command_creates_approval(self):
        self.registry.register_agent(
            "openhands", "OpenHands", "openhands-cli", "cli_adapter",
            ["coding", "general"], owner_id="user:alice",
            state="configured", requires_approval=True,
        )
        self.agents.register("openhands", "OpenHands", "Coding agent", "openhands-cli", owner_id="user:alice")
        self.agents.update_state("openhands", "configured", owner_id="user:alice")
        reply = self.handler.handle_update(self.update("/openhands Implement a feature"))
        self.assertIn("Agent: openhands", reply["text"])
        self.assertIn("Approval required:", reply["text"])

    def test_delegate_routes_to_custom_mcp_agent(self):
        self.registry.register_agent(
            "mcp_research", "Research MCP", "mcp_stdio", "mcp-stdio",
            ["general", "research"], owner_id="user:alice",
            state="configured", requires_approval=True,
        )
        self.agents.register("mcp_research", "Research MCP", "Research agent", "mcp-stdio", owner_id="user:alice")
        self.agents.update_state("mcp_research", "configured", owner_id="user:alice")
        reply = self.handler.handle_update(self.update("/delegate mcp_research Research this topic"))
        self.assertIn("Agent: mcp_research", reply["text"])
        self.assertIn("Approval required:", reply["text"])

    def test_approval_cannot_be_used_for_another_task(self):
        created = self.handler.handle_update(self.update("/task Research this project"))
        task_id = created["text"].split("Task created: ", 1)[1].splitlines()[0]
        approval_id = created["text"].split("Approval required: ", 1)[1].splitlines()[0]
        self.handler.handle_update(self.update(f"/approve {approval_id}"))
        reply = self.handler.handle_update(self.update(f"/enqueue other-task {approval_id}"))
        self.assertIn("Approval does not match", reply["text"])

    def test_owner_scoped_status(self):
        created = self.handler.handle_update(self.update("/task Research this project"))
        task_id = created["text"].split("Task created: ", 1)[1].splitlines()[0]
        self.assertIn(task_id, self.handler.handle_update(self.update(f"/status {task_id}"))["text"])
        self.assertIsNone(self.handler.handle_update(self.update(f"/status {task_id}", user_id=555)))


if __name__ == "__main__":
    unittest.main()
