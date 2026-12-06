import base64
import io
import multiprocessing
import tempfile
import unittest
from pathlib import Path

from src.video.assets import MediaAssetStore


def _save_concurrent_stream(root, filename):
    raw = b"\x89PNG\r\n\x1a\n" + filename.encode("ascii")
    MediaAssetStore(root).save_stream(
        "user:alice", filename + ".png", "image/png", io.BytesIO(raw),
        content_length=len(raw),
    )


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

    def test_stream_upload_exceeds_legacy_base64_limit_without_buffering_contract(self):
        raw = b"\x89PNG\r\n\x1a\n" + b"x" * 5_000_100
        record = self.store.save_stream(
            "user:alice", "long-frame.png", "image/png", io.BytesIO(raw),
            content_length=len(raw),
        )
        self.assertGreater(record["size_bytes"], 5_000_000)
        metadata, stored = self.store.read_bytes("user:alice", record["id"])
        self.assertEqual(metadata["sha256"], record["sha256"])
        self.assertEqual(stored, raw)

    def test_stream_upload_enforces_optional_limit_and_declared_length(self):
        raw = b"\x89PNG\r\n\x1a\n" + b"x" * 128
        with self.assertRaisesRegex(ValueError, "configured deployment limit"):
            self.store.save_stream(
                "user:alice", "large.png", "image/png", io.BytesIO(raw),
                content_length=len(raw), max_bytes=64,
            )
        with self.assertRaisesRegex(ValueError, "ended before"):
            self.store.save_stream(
                "user:alice", "short.png", "image/png", io.BytesIO(raw[:12]),
                content_length=len(raw),
            )
        self.assertEqual(self.store.list_assets("user:alice"), [])

    def test_stream_upload_rejects_invalid_signature_and_cleans_temporary_file(self):
        with self.assertRaisesRegex(ValueError, "do not match"):
            self.store.save_stream(
                "user:alice", "bad.png", "image/png", io.BytesIO(b"not an image"),
                content_length=12,
            )
        self.assertEqual(list(self.store.root.rglob(".asset-stream-*.tmp")), [])

    def test_concurrent_process_uploads_preserve_both_index_records(self):
        context = multiprocessing.get_context("fork")
        processes = [
            context.Process(target=_save_concurrent_stream, args=(str(self.store.root), "first")),
            context.Process(target=_save_concurrent_stream, args=(str(self.store.root), "second")),
        ]
        for process in processes:
            process.start()
        for process in processes:
            process.join(15)
        self.assertEqual([process.exitcode for process in processes], [0, 0])
        rows = self.store.list_assets("user:alice", limit=10)
        self.assertEqual({row["filename"] for row in rows}, {"first.png", "second.png"})

    def test_materialize_copies_large_owned_asset_with_bounded_memory(self):
        raw = b"\\x89PNG\\r\\n\\x1a\\n" + b"x" * 5_000_100
        record = self.store.save_stream(
            "user:alice", "large.png", "image/png", io.BytesIO(raw),
            content_length=len(raw),
        )
        with tempfile.TemporaryDirectory() as workspace:
            materialized = self.store.materialize_to_directory(
                "user:alice", record["id"], workspace,
            )
            self.assertIsNotNone(materialized)
            metadata, path = materialized
            self.assertEqual(metadata["id"], record["id"])
            self.assertEqual(path.name, record["id"] + ".png")
            self.assertEqual(path.stat().st_size, len(raw))
            self.assertEqual(path.read_bytes(), raw)
            self.assertIsNone(self.store.materialize_to_directory(
                "user:bob", record["id"], workspace,
            ))

    def test_materialize_rejects_corrupt_source_and_cleans_destination(self):
        record = self.store.save_base64(
            "user:alice", "scene.png", "image/png",
            base64.b64encode(self.png).decode(),
        )
        source = self.store._asset_path("user:alice", record["id"], ".png")
        source.write_bytes(self.png + b"tampered")
        with tempfile.TemporaryDirectory() as workspace:
            with self.assertRaisesRegex(RuntimeError, "integrity"):
                self.store.materialize_to_directory("user:alice", record["id"], workspace)
            self.assertEqual(list(Path(workspace).iterdir()), [])

    def test_invalid_index_is_not_overwritten(self):
        self.store.root.mkdir(parents=True, exist_ok=True)
        self.store.index_path.write_text("invalid", encoding="utf-8")
        with self.assertRaises(RuntimeError):
            self.store.save_base64("user:alice", "scene.png", "image/png",
                                   base64.b64encode(self.png).decode("ascii"))
        self.assertEqual(self.store.index_path.read_text(encoding="utf-8"), "invalid")


if __name__ == "__main__":
    unittest.main()
