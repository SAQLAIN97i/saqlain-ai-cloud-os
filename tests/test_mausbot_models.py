import json
import unittest

from src.mausbot.control import MausBotCoordinator, MausBotRegistry
from src.mausbot.models import OpenAICompatibleChatAdapter


class FakeResponse:
    def __init__(self, status=200, payload=b""):
        self.status = status
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, size=-1):
        return self.payload[:size]


class OpenAICompatibleChatAdapterTests(unittest.TestCase):
    def setUp(self):
        self.requests = []
        self.response = FakeResponse(200, json.dumps({
            "model": "Qwen/Qwen3-8B", "choices": [{
                "message": {"role": "assistant", "content": "Hello from local Qwen."},
                "finish_reason": "stop",
            }], "usage": {"prompt_tokens": 12, "completion_tokens": 5},
        }).encode())

    def fake_open(self, request, timeout):
        self.requests.append((request, timeout))
        return self.response

    def test_posts_openai_compatible_chat_completion_to_local_server(self):
        adapter = OpenAICompatibleChatAdapter(
            "http://127.0.0.1:8000/v1", "Qwen/Qwen3-8B",
            http_open=self.fake_open,
        )
        result = adapter.complete([{"role": "user", "content": "Hello"}])
        self.assertEqual(result["text"], "Hello from local Qwen.")
        self.assertEqual(result["provider"], "openai-compatible")
        request, timeout = self.requests[0]
        self.assertEqual(request.full_url, "http://127.0.0.1:8000/v1/chat/completions")
        body = json.loads(request.data)
        self.assertEqual(body["model"], "Qwen/Qwen3-8B")
        self.assertEqual(body["messages"], [{"role": "user", "content": "Hello"}])
        self.assertFalse(body["stream"])

    def test_supports_bearer_key_without_embedding_it_in_endpoint(self):
        adapter = OpenAICompatibleChatAdapter(
            "http://localhost:1234/v1", "local-model", api_key="local-key",
            http_open=self.fake_open,
        )
        adapter.complete([{"role": "user", "content": "Hi"}])
        request = self.requests[0][0]
        self.assertEqual(request.get_header("Authorization"), "Bearer local-key")
        self.assertNotIn("local-key", request.full_url)

    def test_remote_models_require_deployment_and_per_request_consent(self):
        with self.assertRaises(ValueError):
            OpenAICompatibleChatAdapter("https://models.example/v1", "remote")
        adapter = OpenAICompatibleChatAdapter(
            "https://models.example/v1", "remote",
            data_policy="remote", allow_remote=True, http_open=self.fake_open,
        )
        messages = [{"role": "user", "content": "Hello"}]
        with self.assertRaises(PermissionError):
            adapter.complete(messages)
        with self.assertRaises(PermissionError):
            adapter.complete(messages, allow_remote=True, data_classification="private")
        result = adapter.complete(messages, allow_remote=True, data_classification="public")
        self.assertEqual(result["text"], "Hello from local Qwen.")

    def test_rejects_public_http_local_endpoints_and_invalid_messages(self):
        with self.assertRaises(ValueError):
            OpenAICompatibleChatAdapter("http://192.168.1.5:8000/v1", "model")
        adapter = OpenAICompatibleChatAdapter(
            "http://127.0.0.1:8000/v1", "model", http_open=self.fake_open,
        )
        with self.assertRaises(ValueError):
            adapter.complete([{"role": "system", "content": ""}])
        with self.assertRaises(ValueError):
            adapter.complete([{"role": "user", "content": "hello", "name": "bad"}])


    def test_accepts_trusted_in_network_llama_cpp_endpoint(self):
        adapter = OpenAICompatibleChatAdapter(
            "http://llama:8080/v1", "Qwen/Qwen3-4B-GGUF:Q4_K_M",
            http_open=self.fake_open,
        )
        result = adapter.complete([{"role": "user", "content": "hello"}])
        self.assertEqual(result["text"], "Hello from local Qwen.")
        self.assertEqual(self.requests[0][0].full_url, "http://llama:8080/v1/chat/completions")

    def test_accepts_trusted_private_localai_chat_endpoint(self):
        adapter = OpenAICompatibleChatAdapter(
            "http://localai:8080/v1", "gemma-4-e2b-it-qat-q4_0",
            http_open=self.fake_open,
        )
        result = adapter.complete([{"role": "user", "content": "hello"}])
        self.assertEqual(result["text"], "Hello from local Qwen.")
        self.assertEqual(self.requests[0][0].full_url, "http://localai:8080/v1/chat/completions")

    def test_rejects_oversized_and_invalid_provider_responses(self):
        adapter = OpenAICompatibleChatAdapter(
            "http://127.0.0.1:8000/v1", "model",
            max_response_bytes=1024, http_open=self.fake_open,
        )
        self.response = FakeResponse(200, b"x" * 1025)
        with self.assertRaises(RuntimeError):
            adapter.complete([{"role": "user", "content": "hello"}])
        self.response = FakeResponse(200, b"not-json")
        with self.assertRaises(RuntimeError):
            adapter.complete([{"role": "user", "content": "hello"}])


class MausBotModelRoutingTests(unittest.TestCase):
    def test_coordinator_routes_to_registered_local_model_adapter(self):
        class FakeModel:
            def complete(self, messages, **kwargs):
                return {"text": "routed response", "model": "fake"}

        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            registry = MausBotRegistry(Path(tmp) / "models.json")
            registry.register_model(
                "agent-managed", "hermes", "Hermes internal model", ["general"],
                owner_id="alice", priority=1,
            )
            registry.register_model(
                "qwen-local", "vllm", "Qwen/Qwen3-8B", ["general", "reasoning"],
                owner_id="alice", endpoint="http://127.0.0.1:8000/v1",
            )
            coordinator = MausBotCoordinator(registry, model_adapters={"qwen-local": FakeModel()})
            result = coordinator.complete_with_model(
                [{"role": "user", "content": "Hello"}], ["general"], owner_id="alice",
            )
            self.assertEqual(result["model_id"], "qwen-local")
            self.assertEqual(result["text"], "routed response")

    def test_coordinator_never_routes_private_data_to_remote_model(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            registry = MausBotRegistry(Path(tmp) / "models.json")
            registry.register_model(
                "remote", "hosted", "model", ["general"],
                owner_id="alice", data_policy="remote", endpoint="https://models.example/v1",
            )
            coordinator = MausBotCoordinator(registry)
            with self.assertRaises(LookupError):
                coordinator.complete_with_model(
                    [{"role": "user", "content": "private"}], ["general"],
                    owner_id="alice", allow_remote=True, data_classification="private",
                )


    def test_coordinator_builds_adapter_for_registered_local_endpoint(self):
        from unittest.mock import patch
        import tempfile
        from pathlib import Path

        class FakeModel:
            def __init__(self, endpoint, model_name, **kwargs):
                self.endpoint = endpoint
                self.model_name = model_name

            def complete(self, messages, **kwargs):
                return {"text": "dynamic local response", "model": self.model_name}

        with tempfile.TemporaryDirectory() as tmp:
            registry = MausBotRegistry(Path(tmp) / "models.json")
            registry.register_model(
                "qwen-local", "llama.cpp", "Qwen/Qwen3-4B-GGUF:Q4_K_M",
                ["general", "coding", "reasoning"], owner_id="alice",
                endpoint="http://llama:8080/v1", data_policy="local",
            )
            coordinator = MausBotCoordinator(registry)
            with patch("src.mausbot.control.OpenAICompatibleChatAdapter", FakeModel):
                result = coordinator.complete_with_model(
                    [{"role": "user", "content": "Hello"}], ["general"],
                    owner_id="alice",
                )
            self.assertEqual(result["model_id"], "qwen-local")
            self.assertEqual(result["text"], "dynamic local response")
            self.assertEqual(result["provider"], "llama.cpp")
            self.assertEqual(coordinator.model_adapters["qwen-local"].endpoint, "http://llama:8080/v1")


if __name__ == "__main__":
    unittest.main()
