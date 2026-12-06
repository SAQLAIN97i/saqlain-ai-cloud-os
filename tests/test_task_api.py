import io
import json
import tempfile
import unittest
from pathlib import Path
from wsgiref.util import setup_testing_defaults

from src.tasks.api import create_app
from src.tasks.store import TaskStore


class TaskApiTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        store = TaskStore(Path(self.temp_dir.name) / "tasks.json")
        self.app = create_app(store, "test-secret")

    def tearDown(self):
        self.temp_dir.cleanup()

    def request(self, method="GET", path="/health", payload=None, token="test-secret"):
        body = b"" if payload is None else json.dumps(payload).encode()
        environ = {}
        setup_testing_defaults(environ)
        environ.update({
            "REQUEST_METHOD": method,
            "PATH_INFO": path,
            "CONTENT_LENGTH": str(len(body)),
            "CONTENT_TYPE": "application/json",
            "HTTP_AUTHORIZATION": f"Bearer {token}" if token else "",
            "wsgi.input": io.BytesIO(body),
        })
        captured = {}
        def start_response(status, headers):
            captured["status"] = status
            captured["headers"] = dict(headers)
        result = b"".join(self.app(environ, start_response))
        return captured, json.loads(result.decode())

    def test_health_requires_auth(self):
        response, body = self.request(token="")
        self.assertTrue(response["status"].startswith("401"))
        self.assertFalse(body["ok"])

    def test_health(self):
        response, body = self.request()
        self.assertTrue(response["status"].startswith("200"))
        self.assertEqual(body["service"], "tasks")

    def test_create_and_list_task(self):
        response, created = self.request("POST", "/tasks", {"title": "Research"})
        self.assertTrue(response["status"].startswith("201"))
        task_id = created["task"]["id"]
        response, listed = self.request("GET", "/tasks")
        self.assertTrue(response["status"].startswith("200"))
        self.assertEqual(listed["tasks"][0]["id"], task_id)

    def test_get_and_update_task(self):
        _, created = self.request("POST", "/tasks", {"title": "Build UI"})
        task_id = created["task"]["id"]
        response, got = self.request("GET", f"/tasks/{task_id}")
        self.assertTrue(response["status"].startswith("200"))
        response, updated = self.request("PATCH", f"/tasks/{task_id}/status", {"status": "running"})
        self.assertTrue(response["status"].startswith("200"))
        self.assertEqual(updated["task"]["status"], "running")

    def test_invalid_task_status(self):
        _, created = self.request("POST", "/tasks", {"title": "Build UI"})
        task_id = created["task"]["id"]
        response, _ = self.request("PATCH", f"/tasks/{task_id}/status", {"status": "execute"})
        self.assertTrue(response["status"].startswith("400"))

    def test_missing_task(self):
        response, _ = self.request("GET", "/tasks/00000000-0000-0000-0000-000000000000")
        self.assertTrue(response["status"].startswith("404"))

    def test_rejects_oversized_body(self):
        body = b"x" * 16385
        environ = {}
        setup_testing_defaults(environ)
        environ.update({"REQUEST_METHOD": "POST", "PATH_INFO": "/tasks",
                        "CONTENT_LENGTH": str(len(body)), "HTTP_AUTHORIZATION": "Bearer test-secret",
                        "wsgi.input": io.BytesIO(body)})
        captured = {}
        result = b"".join(self.app(environ, lambda status, headers: captured.update(status=status)))
        self.assertTrue(captured["status"].startswith("413"))
        self.assertIn(b"body_too_large", result)


if __name__ == "__main__":
    unittest.main()
