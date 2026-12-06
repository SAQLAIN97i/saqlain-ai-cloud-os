import tempfile
import unittest
from pathlib import Path

from src.coding.workspace import CodingWorkspace


class CodingWorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        (self.root / "src").mkdir()
        (self.root / "src" / "app.py").write_text("print('old')\n", encoding="utf-8")
        self.workspace = CodingWorkspace(self.root)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_inspect_file(self):
        result = self.workspace.inspect_file("src/app.py")
        self.assertEqual(result["content"], "print('old')\n")
        self.assertEqual(result["path"], "src/app.py")

    def test_proposal_returns_diff_without_mutating_file(self):
        result = self.workspace.propose_edit("src/app.py", "print('new')\n")
        self.assertEqual(result["status"], "review_required")
        self.assertIn("-print('old')", result["diff"])
        self.assertIn("+print('new')", result["diff"])
        self.assertEqual((self.root / "src" / "app.py").read_text(encoding="utf-8"), "print('old')\n")

    def test_rejects_traversal_absolute_and_restricted_paths(self):
        for path in ("../outside.py", "/etc/passwd.py", ".env", "data/private.json", "node_modules/pkg/index.js"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.workspace.inspect_file(path)

    def test_rejects_unsupported_and_oversized_files(self):
        (self.root / "src" / "secret.pem").write_text("secret", encoding="utf-8")
        with self.assertRaises(ValueError):
            self.workspace.inspect_file("src/secret.pem")
        (self.root / "src" / "large.py").write_text("x" * 256001, encoding="utf-8")
        with self.assertRaises(ValueError):
            self.workspace.inspect_file("src/large.py")
        with self.assertRaises(ValueError):
            self.workspace.propose_edit("src/app.py", "x" * 256001)

    def test_rejects_symlink(self):
        outside = self.root.parent / (self.root.name + "-outside.py")
        outside.write_text("private", encoding="utf-8")
        try:
            (self.root / "src" / "linked.py").symlink_to(outside)
            with self.assertRaises(ValueError):
                self.workspace.inspect_file("src/linked.py")
        finally:
            outside.unlink(missing_ok=True)

    def test_missing_file(self):
        with self.assertRaises(FileNotFoundError):
            self.workspace.inspect_file("src/missing.py")


if __name__ == "__main__":
    unittest.main()
