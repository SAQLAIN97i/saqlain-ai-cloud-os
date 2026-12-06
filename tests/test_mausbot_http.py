import io
import json
import tempfile
import unittest
from pathlib import Path

from src.auth.identity import Actor, TokenAuthenticator
from src.mausbot.control import MausBotCoordinator, MausBotRegistry
from src.mausbot.http import MausBotHTTPAPI


class MausBotHTTPAPITests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.registry = MausBotRegistry(Path(self.temp.name) / "registry.json")
        self.auth = TokenAuthenticator({
            "alice-token-0123456789abcdef0123456789": Actor("user:alice", "admin"),
            "bob-token-0123456789abcdef0123456789": Actor("user:bob", "user"),
        })
        self.app = MausBotHTTPAPI(
            lambda env, start: self._respond(start, "200 OK", {"delegated": True}),
            self.registry, MausBotCoordinator(self.registry),
            "unused-token", "user:default", self.auth,
        )

    def tearDown(self):
        self.temp.cleanup()

    @staticmethod
    def _respond(start_response, status, payload):
        body = json.dumps(payload).encode()
        start_response(status, [("Content-Type", "application/json"), ("Content-Length", str(len(body)))])
        return [body]

    def request(self, method, path, token="alice-token-0123456789abcdef0123456789", payload=None):
        raw = b"" if payload is None else json.dumps(payload).encode()
        environ = {
            "REQUEST_METHOD": method, "PATH_INFO": path,
            "HTTP_AUTHORIZATION": "Bearer " + token,
            "CONTENT_LENGTH": str(len(raw)), "wsgi.input": io.BytesIO(raw),
        }
        captured = {}
        def start(status, headers):
            captured["status"] = status
            captured["headers"] = dict(headers)
        body = b"".join(self.app(environ, start))
        return captured["status"], json.loads(body.decode())

    def test_catalog_endpoint(self):
        status, body = self.request("GET", "/mausbot/catalog")
        self.assertEqual(status, "200 OK")
        self.assertIn("opencode", body["agents"])
        self.assertIn("qwen-omni", body["models"])

    def test_agent_and_model_registration_are_actor_scoped(self):
        status, agent = self.request("POST", "/mausbot/agents", payload={
            "id": "opencode", "name": "OpenCode", "adapter": "opencode",
            "protocol": "cli_adapter", "capabilities": ["coding"],
            "state": "configured",
        })
        self.assertEqual(status, "201 Created")
        self.assertEqual(agent["agent"]["owner_id"], "user:alice")
        self.request("POST", "/mausbot/models", payload={
            "id": "qwen-local", "provider": "vllm", "model_name": "Qwen Coder",
            "capabilities": ["coding"], "endpoint": "http://127.0.0.1:8000/v1",
        })
        _, alice = self.request("GET", "/mausbot/agents")
        _, bob = self.request("GET", "/mausbot/agents", token="bob-token-0123456789abcdef0123456789")
        self.assertEqual(len(alice["agents"]), 1)
        self.assertEqual(bob["agents"], [])

    def test_plan_endpoint_returns_dry_run_and_approval_requirement(self):
        self.request("POST", "/mausbot/agents", payload={
            "id": "opencode", "name": "OpenCode", "adapter": "opencode",
            "protocol": "cli_adapter", "capabilities": ["coding"],
            "state": "configured", "requires_approval": True,
        })
        self.request("POST", "/mausbot/models", payload={
            "id": "qwen-local", "provider": "vllm", "model_name": "Qwen Coder",
            "capabilities": ["coding"], "endpoint": "http://127.0.0.1:8000/v1",
        })
        status, result = self.request("POST", "/mausbot/plan", payload={
            "task": "Review this repository", "required_capabilities": ["coding"],
            "model_capabilities": ["coding"], "risk": "write",
        })
        self.assertEqual(status, "200 OK")
        self.assertEqual(result["plan"]["agent"]["id"], "opencode")
        self.assertEqual(result["plan"]["model"]["id"], "qwen-local")
        self.assertTrue(result["plan"]["approval_required"])
        self.assertIn("Plan only", result["note"])

    def test_chat_endpoint_routes_to_registered_local_model(self):
        class FakeModel:
            def complete(self, messages, **kwargs):
                return {"text": "Hello from the local model", "model": "test-model"}

        self.registry.register_model(
            "qwen-local", "vllm", "Qwen/Qwen3-8B", ["general"],
            owner_id="user:alice", endpoint="http://127.0.0.1:8000/v1",
        )
        self.app.coordinator.model_adapters["qwen-local"] = FakeModel()
        status, result = self.request("POST", "/mausbot/chat", payload={
            "messages": [{"role": "user", "content": "Hello"}],
            "required_capabilities": ["general"],
        })
        self.assertEqual(status, "200 OK")
        self.assertEqual(result["result"]["model_id"], "qwen-local")
        self.assertEqual(result["result"]["text"], "Hello from the local model")

    def test_chat_endpoint_rejects_non_boolean_remote_consent(self):
        status, result = self.request("POST", "/mausbot/chat", payload={
            "messages": [{"role": "user", "content": "Hello"}],
            "required_capabilities": ["general"], "allow_remote": "false",
        })
        self.assertEqual(status, "400 Bad Request")
        self.assertEqual(result["error"], "invalid_request")

    def test_unauthorized_and_oversized_requests_rejected(self):
        raw = b'{}'
        env = {"REQUEST_METHOD": "GET", "PATH_INFO": "/mausbot/agents",
               "HTTP_AUTHORIZATION": "Bearer invalid-token-0123456789abcdef", "CONTENT_LENGTH": "0",
               "wsgi.input": io.BytesIO(b"")}
        captured = {}
        def start(status, headers): captured["status"] = status
        b"".join(self.app(env, start))
        self.assertEqual(captured["status"], "401 Unauthorized")

        env["HTTP_AUTHORIZATION"] = "Bearer alice-token-0123456789abcdef0123456789"
        env["REQUEST_METHOD"] = "POST"
        env["PATH_INFO"] = "/mausbot/agents"
        env["CONTENT_LENGTH"] = "20000"
        env["wsgi.input"] = io.BytesIO(raw)
        b"".join(self.app(env, start))
        self.assertEqual(captured["status"], "413 Payload Too Large")

    def test_non_mausbot_paths_delegate_to_existing_workspace(self):
        status, body = self.request("GET", "/health")
        self.assertEqual(status, "200 OK")
        self.assertEqual(body, {"delegated": True})


if __name__ == "__main__":
    unittest.main()
