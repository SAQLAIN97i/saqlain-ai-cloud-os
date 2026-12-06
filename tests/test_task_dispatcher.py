import tempfile
import unittest
from pathlib import Path

from src.agents.registry import AgentRegistry
from src.tasks.dispatcher import DispatchError, TaskDispatcher
from src.tasks.store import TaskStore


class FakeAdapter:
    def __init__(self, result=None, error=None):
        self.result = result or {"accepted": True, "job_id": "fake-job-1"}
        self.error = error
        self.calls = []

    def dispatch(self, task):
        self.calls.append(task)
        if self.error:
            raise self.error
        return self.result


class TaskDispatcherTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.tasks = TaskStore(root / "tasks.json")
        self.agents = AgentRegistry(root / "agents.json")
        self.agents.register("research", "Research Agent", "Research")
        self.agents.update_state("research", "configured")
        self.adapter = FakeAdapter()
        self.dispatcher = TaskDispatcher(self.tasks, self.agents, {"research": self.adapter})
        self.task = self.tasks.create_task("Research a topic")
        self.tasks.assign_agent(self.task["id"], "research")

    def tearDown(self):
        self.temp.cleanup()

    def test_dispatches_to_injected_adapter(self):
        result = self.dispatcher.dispatch(self.task["id"])
        self.assertEqual(result["agent_id"], "research")
        self.assertEqual(result["task"]["status"], "running")
        self.assertEqual(len(self.adapter.calls), 1)

    def test_rejects_unassigned_task(self):
        task = self.tasks.create_task("Unassigned")
        with self.assertRaisesRegex(DispatchError, "task_unassigned"):
            self.dispatcher.dispatch(task["id"])
        self.assertEqual(self.tasks.get_task(task["id"])["status"], "queued")

    def test_rejects_unconfigured_agent(self):
        self.agents.update_state("research", "planned")
        with self.assertRaisesRegex(DispatchError, "agent_not_ready"):
            self.dispatcher.dispatch(self.task["id"])
        self.assertEqual(self.tasks.get_task(self.task["id"])["status"], "queued")

    def test_rejects_missing_adapter(self):
        dispatcher = TaskDispatcher(self.tasks, self.agents, {})
        with self.assertRaisesRegex(DispatchError, "agent_adapter_unavailable"):
            dispatcher.dispatch(self.task["id"])
        self.assertEqual(self.tasks.get_task(self.task["id"])["status"], "queued")

    def test_rejects_non_queued_task(self):
        self.tasks.update_status(self.task["id"], "completed")
        with self.assertRaisesRegex(DispatchError, "task_not_queued"):
            self.dispatcher.dispatch(self.task["id"])

    def test_adapter_failure_marks_task_failed(self):
        adapter = FakeAdapter(error=RuntimeError("simulated"))
        dispatcher = TaskDispatcher(self.tasks, self.agents, {"research": adapter})
        with self.assertRaisesRegex(DispatchError, "agent_dispatch_failed"):
            dispatcher.dispatch(self.task["id"])
        self.assertEqual(self.tasks.get_task(self.task["id"])["status"], "failed")


if __name__ == "__main__":
    unittest.main()
