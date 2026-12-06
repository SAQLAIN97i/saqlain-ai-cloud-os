import tempfile
import unittest
from pathlib import Path

from src.files.store import WorkspaceFileStore


class WorkspaceFileStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.store = WorkspaceFileStore(Path(self.temp_dir.name) / "private-files")

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_save_list_read_delete(self):
        row = self.store.save("user:alice", "notes.md", "# Project\nKeep files private.")
        self.assertEqual(row["owner_id"], "user:alice")
        self.assertEqual(self.store.list_files("user:alice")[0]["id"], row["id"])
        result = self.store.read("user:alice", row["id"])
        self.assertEqual(result["content"], "# Project\nKeep files private.")
        self.assertTrue(self.store.delete("user:alice", row["id"]))
        self.assertIsNone(self.store.read("user:alice", row["id"]))

    def test_owner_isolation(self):
        row = self.store.save("user:alice", "secret.txt", "Alice private content")
        self.assertEqual(self.store.list_files("user:bob"), [])
        self.assertIsNone(self.store.read("user:bob", row["id"]))
        self.assertFalse(self.store.delete("user:bob", row["id"]))
        self.assertEqual(self.store.read("user:alice", row["id"])["content"], "Alice private content")

    def test_rejects_paths_extensions_and_oversized_content(self):
        for name in ("../escape.txt", "/tmp/escape.txt", "folder\\file.txt", ".hidden.txt"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.store.save("user:alice", name, "no")
        with self.assertRaises(ValueError):
            self.store.save("user:alice", "payload.py", "print(1)")
        with self.assertRaises(ValueError):
            self.store.save("user:alice", "large.txt", "x" * 1_000_001)

    def test_file_id_is_not_a_path(self):
        with self.assertRaises(ValueError):
            self.store.read("user:alice", "../../outside")

    def test_persists_across_instances(self):
        row = self.store.save("user:alice", "persist.json", '{"ready":true}')
        reopened = WorkspaceFileStore(self.store.root)
        self.assertEqual(reopened.read("user:alice", row["id"])["content"], '{"ready":true}')


if __name__ == "__main__":
    unittest.main()
