import tempfile
import unittest
from pathlib import Path

from src.memory.store import MemoryStore


class MemoryStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.store = MemoryStore(Path(self.temp_dir.name) / "memory.json")

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_save_list_search_and_delete(self):
        row = self.store.save("user:alice", "Project direction", "Use Hermes as orchestrator", "architecture")
        self.assertEqual(row["owner_id"], "user:alice")
        self.assertEqual(self.store.list_memories("user:alice")[0]["id"], row["id"])
        self.assertEqual(self.store.search("user:alice", "hermes")[0]["id"], row["id"])
        self.assertTrue(self.store.delete("user:alice", row["id"]))
        self.assertEqual(self.store.list_memories("user:alice"), [])

    def test_owner_isolation_for_list_search_and_delete(self):
        row = self.store.save("user:alice", "Private note", "Alice only")
        self.assertEqual(self.store.list_memories("user:bob"), [])
        self.assertEqual(self.store.search("user:bob", "private"), [])
        self.assertFalse(self.store.delete("user:bob", row["id"]))
        self.assertEqual(len(self.store.list_memories("user:alice")), 1)

    def test_rejects_invalid_inputs_and_bounds(self):
        with self.assertRaises(ValueError):
            self.store.save("user:alice", "", "content")
        with self.assertRaises(ValueError):
            self.store.save("user:alice", "title", "x" * 8001)
        with self.assertRaises(ValueError):
            self.store.list_memories("user:alice", 0)
        with self.assertRaises(ValueError):
            self.store.search("user:alice", "")

    def test_persists_across_store_instances(self):
        self.store.save("user:alice", "Persistent", "Survives restart")
        reopened = MemoryStore(self.store.path)
        self.assertEqual(reopened.search("user:alice", "restart")[0]["title"], "Persistent")


if __name__ == "__main__":
    unittest.main()
