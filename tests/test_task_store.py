import tempfile
import unittest
from pathlib import Path

from src.tasks.store import TaskStore, VALID_STATUSES


class TaskStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.store = TaskStore(Path(self.temp_dir.name) / "data" / "tasks.json")

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_create_and_retrieve_task(self):
        task = self.store.create_task("Research topic", "Find reliable sources")
        self.assertEqual(task["status"], "queued")
        self.assertEqual(self.store.get_task(task["id"])["title"], "Research topic")

    def test_list_tasks(self):
        self.store.create_task("One")
        self.store.create_task("Two")
        self.assertEqual(len(self.store.list_tasks()), 2)

    def test_update_status(self):
        task = self.store.create_task("Build dashboard")
        updated = self.store.update_status(task["id"], "running")
        self.assertEqual(updated["status"], "running")
        self.assertIn(updated["status"], VALID_STATUSES)

    def test_unknown_task_returns_none(self):
        self.assertIsNone(self.store.get_task("missing"))
        self.assertIsNone(self.store.update_status("missing", "completed"))

    def test_rejects_empty_title(self):
        with self.assertRaises(ValueError):
            self.store.create_task("   ")

    def test_rejects_overlong_title(self):
        with self.assertRaises(ValueError):
            self.store.create_task("x" * 161)

    def test_rejects_overlong_description(self):
        with self.assertRaises(ValueError):
            self.store.create_task("Valid", "x" * 4001)

    def test_rejects_invalid_status(self):
        task = self.store.create_task("Valid")
        with self.assertRaises(ValueError):
            self.store.update_status(task["id"], "execute_shell")

    def test_persists_across_instances(self):
        task = self.store.create_task("Persistent")
        second_store = TaskStore(self.store.path)
        self.assertEqual(second_store.get_task(task["id"])["title"], "Persistent")

    def test_refuses_to_overwrite_corrupt_store(self):
        self.store.path.parent.mkdir(parents=True, exist_ok=True)
        self.store.path.write_text("{broken", encoding="utf-8")
        with self.assertRaises(RuntimeError):
            self.store.create_task("Do not erase existing data")


if __name__ == "__main__":
    unittest.main()
