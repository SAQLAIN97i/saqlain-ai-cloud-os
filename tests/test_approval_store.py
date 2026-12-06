import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from src.approvals.store import ApprovalStore


class ApprovalStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "approvals.json"
        self.store = ApprovalStore(self.path)

    def tearDown(self):
        self.temp.cleanup()

    def test_create_pending_approval(self):
        row = self.store.create("publish_video", "Publish final video", "user:42")
        self.assertEqual(row["status"], "pending")
        self.assertEqual(len(self.store.list_pending()), 1)

    def test_approve_once(self):
        row = self.store.create("delete_file", "Delete generated file", "user:42")
        result = self.store.decide(row["id"], "approved", "user:42")
        self.assertEqual(result["status"], "approved")
        with self.assertRaises(ValueError):
            self.store.decide(row["id"], "rejected", "user:42")

    def test_reject(self):
        row = self.store.create("send_message", "Send external message", "user:42")
        result = self.store.decide(row["id"], "rejected", "user:42")
        self.assertEqual(result["status"], "rejected")

    def test_invalid_decision(self):
        with self.assertRaises(ValueError):
            self.store.decide("x", "run", "user:42")

    def test_invalid_ttl(self):
        with self.assertRaises(ValueError):
            self.store.create("publish", "Publish", "user:42", ttl_minutes=0)

    def test_expired_approval_cannot_be_approved(self):
        row = self.store.create("publish", "Publish", "user:42")
        rows = json.loads(self.path.read_text(encoding="utf-8"))
        rows[0]["expires_at"] = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
        self.path.write_text(json.dumps(rows), encoding="utf-8")
        with self.assertRaises(ValueError):
            self.store.decide(row["id"], "approved", "user:42")
        self.assertEqual(self.store.list_pending(), [])

    def test_unknown_approval(self):
        self.assertIsNone(self.store.decide("missing", "approved", "user:42"))


if __name__ == "__main__":
    unittest.main()
