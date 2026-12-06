import base64
import tempfile
import unittest
from pathlib import Path

from src.video.assets import MediaAssetStore


class MediaAssetStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.store = MediaAssetStore(Path(self.temp_dir.name) / "assets")
        self.png = b"\x89PNG\r\n\x1a\n" + b"test-image-data"

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_save_list_read_and_delete(self):
        record = self.store.save_base64("user:alice", "scene.png", "image/png",
                                        base64.b64encode(self.png).decode("ascii"))
        self.assertEqual(record["size_bytes"], len(self.png))
        self.assertEqual(self.store.list_assets("user:alice")[0]["id"], record["id"])
        metadata, raw = self.store.read_bytes("user:alice", record["id"])
        self.assertEqual(metadata["sha256"], record["sha256"])
        self.assertEqual(raw, self.png)
        self.assertTrue(self.store.delete("user:alice", record["id"]))
        self.assertIsNone(self.store.read_bytes("user:alice", record["id"]))

    def test_owner_isolation(self):
        record = self.store.save_base64("user:alice", "scene.png", "image/png",
                                        base64.b64encode(self.png).decode("ascii"))
        self.assertEqual(self.store.list_assets("user:bob"), [])
        self.assertIsNone(self.store.read_bytes("user:bob", record["id"]))
        self.assertFalse(self.store.delete("user:bob", record["id"]))

    def test_rejects_invalid_base64_mime_and_signature(self):
        for args in (
            ("bad.txt", "image/png", "not base64"),
            ("scene.png", "application/octet-stream", base64.b64encode(self.png).decode("ascii")),
            ("scene.png", "image/jpeg", base64.b64encode(self.png).decode("ascii")),
        ):
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.store.save_base64("user:alice", *args)

    def test_rejects_unsafe_names_and_empty_content(self):
        for name in ("../scene.png", "/tmp/scene.png", ""):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.store.save_base64("user:alice", name, "image/png",
                                       base64.b64encode(self.png).decode("ascii"))
        with self.assertRaises(ValueError):
            self.store.save_base64("user:alice", "empty.png", "image/png", "")

    def test_persistent_store_and_integrity_check(self):
        record = self.store.save_base64("user:alice", "scene.png", "image/png",
                                        base64.b64encode(self.png).decode("ascii"))
        reopened = MediaAssetStore(self.store.root)
        self.assertEqual(reopened.read_bytes("user:alice", record["id"])[1], self.png)
        metadata, raw = reopened.read_bytes("user:alice", record["id"])
        path = reopened._asset_path("user:alice", record["id"], ".png")
        path.write_bytes(raw + b"tampered")
        with self.assertRaises(RuntimeError):
            reopened.read_bytes("user:alice", record["id"])

    def test_invalid_index_is_not_overwritten(self):
        self.store.root.mkdir(parents=True, exist_ok=True)
        self.store.index_path.write_text("invalid", encoding="utf-8")
        with self.assertRaises(RuntimeError):
            self.store.save_base64("user:alice", "scene.png", "image/png",
                                   base64.b64encode(self.png).decode("ascii"))
        self.assertEqual(self.store.index_path.read_text(encoding="utf-8"), "invalid")


if __name__ == "__main__":
    unittest.main()
