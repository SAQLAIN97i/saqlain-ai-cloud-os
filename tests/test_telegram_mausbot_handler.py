import io
import json
import tempfile
import unittest
from pathlib import Path

from src.agents.registry import AgentRegistry
from src.approvals.store import ApprovalStore
from src.jobs.sqlite_queue import SQLiteJobQueue
from src.jobs.worker import Worker
from src.mausbot.control import MausBotCoordinator, MausBotRegistry, SQLitePlanStore
from src.telegram.mausbot_handler import MausBotTelegramHandler, parse_actor_map
from src.tasks.store import TaskStore


class FakeQueueAdapter:
    def execute(self, payload, heartbeat):
        return {"accepted": True, "task_id": payload["task_id"]}


class TelegramMausBotHandlerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.owner = "user:alice"
        self.registry = MausBotRegistry(self.root / "mausbot-registry.json")
        self.registry.register_agent(
            "opencode", "OpenCode", "opencode", "http_server_adapter",
            ["general", "coding"], owner_id=self.owner,
            state="configured", requires_approval=True,
        )
        self.agents = AgentRegistry(self.root / "agents.json")
        self.agents.register("opencode", "OpenCode", "Coding worker", "opencode-http", owner_id=self.owner)
        self.agents.update_state("opencode", "configured", owner_id=self.owner)
        self.tasks = TaskStore(self.root / "tasks.json")
        self.approvals = ApprovalStore(self.root / "approvals.json")
        self.queue = SQLiteJobQueue(self.root / "jobs.sqlite3")
        self.plans = SQLitePlanStore(self.root / "mausbot-plans.sqlite3")
        self.coordinator = MausBotCoordinator(self.registry, plan_store=self.plans)
        self.handler = MausBotTelegramHandler(
            self.coordinator, self.registry, self.tasks, self.agents,
            self.queue, self.approvals, {123456: self.owner},
        )

    def tearDown(self):
        self.temp.cleanup()

    @staticmethod
    def update(user_id, text):
        return {"message": {
            "from": {"id": user_id},
            "chat": {"id": user_id, "type": "private"},
            "text": text,
        }}

    def test_task_requires_approval_and_enqueue_carries_durable_plan_id(self):
        response = self.handler.handle_update(self.update(123456, "/task Summarize this repository"))
        self.assertEqual(response["chat_id"], 123456)
        self.assertIn("Approval required:", response["text"])
        lines = response["text"].splitlines()
        task_id = next(line.split(": ", 1)[1] for line in lines if line.startswith("Task created:"))
        approval_id = next(line.split(": ", 1)[1] for line in lines if line.startswith("Approval required:"))
        approval = self.approvals.get(approval_id, owner_id=self.owner)
        self.assertEqual(approval["metadata"]["task_id"], task_id)
        plan_id = approval["metadata"]["mausbot_plan_id"]
        self.assertEqual(self.plans.get(plan_id, self.owner)["store_status"], "planned")

        approved = self.handler.handle_update(self.update(123456, f"/approve {approval_id}"))
        self.assertIn("Approved:", approved["text"])
        queued = self.handler.handle_update(self.update(123456, f"/enqueue {task_id} {approval_id}"))
        self.assertIn("Queued task", queued["text"])
        job = self.queue.list_jobs(owner_id=self.owner)[0]
        self.assertEqual(job["payload"]["mausbot_plan_id"], plan_id)

        worker = Worker(
            self.queue, self.agents, {"opencode": FakeQueueAdapter()}, "telegram-test-worker",
            lease_seconds=60, tasks=self.tasks, mausbot_plan_store=self.plans,
        )
        result = worker.run_once()
        self.assertEqual(result["job"]["status"], "completed")
        self.assertEqual(self.plans.get(plan_id, self.owner)["store_status"], "completed")

    def test_unauthorized_telegram_user_is_ignored(self):
        self.assertIsNone(self.handler.handle_update(self.update(999999, "/help")))

    def test_actor_map_parser_rejects_invalid_keys_and_values(self):
        self.assertEqual(parse_actor_map('{"123456":"user:alice"}'), {123456: "user:alice"})
        with self.assertRaises(ValueError):
            parse_actor_map('{"not-a-number":"user:alice"}')
        with self.assertRaises(ValueError):
            parse_actor_map('{"123456":""}')

    def test_reject_cancels_task_without_queueing(self):
        response = self.handler.handle_update(self.update(123456, "/task Review the code"))
        task_id = next(line.split(": ", 1)[1] for line in response["text"].splitlines() if line.startswith("Task created:"))
        approval_id = next(line.split(": ", 1)[1] for line in response["text"].splitlines() if line.startswith("Approval required:"))
        rejected = self.handler.handle_update(self.update(123456, f"/reject {approval_id}"))
        self.assertIn("Rejected:", rejected["text"])
        self.assertEqual(self.tasks.get_task(task_id, owner_id=self.owner)["status"], "cancelled")
        self.assertEqual(self.queue.list_jobs(owner_id=self.owner), [])


if __name__ == "__main__":
    unittest.main()
