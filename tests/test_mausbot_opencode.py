import base64
import json
import tempfile
from urllib.parse import parse_qs, urlsplit
import unittest
from pathlib import Path

from src.mausbot.opencode import OpenCodeHTTPAdapter


class FakeResponse:
    def __init__(self, status, payload=b""):
        self.status = status
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, size=-1):
        return self.payload[:size]


class OpenCodeHTTPAdapterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.workspace = Path(self.temp.name) / "project"
        self.workspace.mkdir()
        self.requests = []
        self.responses = [
            FakeResponse(200, b'{"id":"session-123"}'),
            FakeResponse(200, b'{"accepted":true}'),
            FakeResponse(204),
            FakeResponse(200, json.dumps({
                "items": [{
                    "info": {"role": "assistant"},
                    "parts": [{"type": "text", "text": "Repository reviewed."}],
                }]
            }).encode()),
        ]

    def tearDown(self):
        self.temp.cleanup()

    def fake_open(self, request, timeout):
        self.requests.append((request, timeout))
        return self.responses.pop(0)

    def test_executes_through_documented_loopback_session_api(self):
        adapter = OpenCodeHTTPAdapter(
            "http://127.0.0.1:4096", self.workspace, password="local-secret",
            agent="build", model={"providerID": "ollama", "modelID": "qwen-coder"},
            http_open=self.fake_open,
        )
        result = adapter.execute({"prompt": "Review this repository"}, {"owner_id": "alice"})
        self.assertEqual(result["provider"], "opencode")
        self.assertEqual(result["text"], "Repository reviewed.")
        self.assertEqual(result["session_id"], "session-123")
        self.assertEqual(len(self.requests), 4)
        create_request = self.requests[0][0]
        self.assertIn("location%5Bdirectory%5D=", create_request.full_url)
        self.assertEqual(json.loads(create_request.data), {"title": "MausBot Review this repository"})
        expected_auth = "Basic " + base64.b64encode(b"opencode:local-secret").decode("ascii")
        self.assertEqual(create_request.get_header("Authorization"), expected_auth)
        prompt_request = self.requests[1][0]
        prompt_body = json.loads(prompt_request.data)
        self.assertEqual(prompt_body["agent"], "build")
        self.assertEqual(prompt_body["model"], {"providerID": "ollama", "modelID": "qwen-coder"})
        self.assertEqual(prompt_body["parts"][0]["text"], "Review this repository")
        self.assertTrue(self.requests[2][0].full_url.endswith("/api/experimental/session/session-123/wait"))
        self.assertTrue(self.requests[3][0].full_url.endswith("/api/session/session-123/message?limit=20&order=desc&type=assistant"))

    def test_payload_cannot_override_workspace_or_target_url(self):
        adapter = OpenCodeHTTPAdapter(
            "http://localhost:4096", self.workspace,
            http_open=self.fake_open,
        )
        adapter.execute({"prompt": "Inspect", "workspace_dir": "/etc", "endpoint": "https://evil.example"}, {})
        query = parse_qs(urlsplit(self.requests[0][0].full_url).query)
        self.assertEqual(query["location[directory]"][0], str(self.workspace))
        self.assertNotIn("evil.example", self.requests[0][0].full_url)

    def test_rejects_non_loopback_server_and_invalid_workspace(self):
        with self.assertRaises(ValueError):
            OpenCodeHTTPAdapter("https://opencode.example", self.workspace)
        with self.assertRaises(ValueError):
            OpenCodeHTTPAdapter("http://192.168.1.5:4096", self.workspace)
        with self.assertRaises(ValueError):
            OpenCodeHTTPAdapter("http://127.0.0.1:4096", self.workspace / "missing")

    def test_rejects_invalid_model_and_prompt(self):
        with self.assertRaises(ValueError):
            OpenCodeHTTPAdapter("http://127.0.0.1:4096", self.workspace, model={"modelID": "x"})
        adapter = OpenCodeHTTPAdapter("http://127.0.0.1:4096", self.workspace, http_open=self.fake_open)
        with self.assertRaises(ValueError):
            adapter.execute({"prompt": ""}, {})

    def test_rejects_invalid_session_and_missing_assistant_text(self):
        self.responses = [FakeResponse(200, b'{"id":"../bad"}')]
        adapter = OpenCodeHTTPAdapter("http://127.0.0.1:4096", self.workspace, http_open=self.fake_open)
        with self.assertRaises(RuntimeError):
            adapter.execute({"prompt": "Do work"}, {})
        self.responses = [
            FakeResponse(200, b'{"id":"session-123"}'),
            FakeResponse(200, b'{}'), FakeResponse(204),
            FakeResponse(200, b'{"items":[]}'),
        ]
        with self.assertRaises(RuntimeError):
            adapter.execute({"prompt": "Do work"}, {})


if __name__ == "__main__":
    unittest.main()
