"""Tests for owner-scoped registration of the local Codespaces chat model."""
from __future__ import annotations

import io
import json
import tempfile
import unittest
from pathlib import Path
from wsgiref.util import setup_testing_defaults

from src.deployment.local_model import register_local_chat_model
from src.deployment.workspace_api import build_application
from src.mausbot.control import MausBotRegistry


def api_request(app, token: str, path: str):
    environ = {}
    setup_testing_defaults(environ)
    environ.update({
        "REQUEST_METHOD": "GET",
        "PATH_INFO": path,
        "CONTENT_LENGTH": "0",
        "HTTP_AUTHORIZATION": "Bearer " + token,
        "wsgi.input": io.BytesIO(b""),
    })
    captured = {}
    body = b"".join(app(environ, lambda status, headers: captured.update(status=status)))
    return captured["status"], json.loads(body.decode("utf-8"))


class LocalModelRegistrationTests(unittest.TestCase):
    def test_registers_owner_scoped_apache_qwen_model_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as temp:
            registry = MausBotRegistry(Path(temp) / "registry.json")
            env = {"SAQLAIN_LOCAL_MODEL_ENABLED": "1"}
            first = register_local_chat_model(registry, "user:owner", env)
            second = register_local_chat_model(registry, "user:owner", env)
            self.assertEqual(first["id"], "qwen3-4b-local")
            self.assertEqual(first["provider"], "llama.cpp")
            self.assertEqual(first["model_name"], "Qwen/Qwen3-4B-GGUF:Q4_K_M")
            self.assertEqual(first["endpoint"], "http://llama:8080/v1")
            self.assertEqual(first["license"], "Apache-2.0")
            self.assertEqual(first, second)
            self.assertEqual(len(registry.list_models("user:owner")), 1)
            self.assertEqual(registry.list_models("another-owner"), [])

    def test_disabled_local_model_registers_nothing(self):
        with tempfile.TemporaryDirectory() as temp:
            registry = MausBotRegistry(Path(temp) / "registry.json")
            self.assertIsNone(register_local_chat_model(
                registry, "user:owner", {"SAQLAIN_LOCAL_MODEL_ENABLED": "0"},
            ))
            self.assertEqual(registry.list_models("user:owner"), [])

    def test_rejects_non_boolean_switch_and_remote_endpoint(self):
        with tempfile.TemporaryDirectory() as temp:
            registry = MausBotRegistry(Path(temp) / "registry.json")
            with self.assertRaises(ValueError):
                register_local_chat_model(registry, "user:owner", {"SAQLAIN_LOCAL_MODEL_ENABLED": "sometimes"})
            with self.assertRaises(ValueError):
                register_local_chat_model(registry, "user:owner", {
                    "SAQLAIN_LOCAL_MODEL_ENABLED": "1",
                    "SAQLAIN_LOCAL_MODEL_ENDPOINT": "https://public.example/v1",
                })

    def test_localai_model_can_be_registered_as_the_chat_provider(self):
        with tempfile.TemporaryDirectory() as temp:
            registry = MausBotRegistry(Path(temp) / "registry.json")
            row = register_local_chat_model(registry, "user:owner", {
                "SAQLAIN_LOCAL_MODEL_ENABLED": "1",
                "SAQLAIN_LOCAL_MODEL_PROVIDER": "LocalAI",
                "SAQLAIN_LOCAL_MODEL_ID": "localai-chat",
            })
            self.assertEqual(row["provider"], "LocalAI")
            self.assertEqual(row["endpoint"], "http://localai:8080/v1")
            self.assertEqual(row["model_name"], "gemma-4-e2b-it-qat-q4_0")
            self.assertEqual(row["capabilities"], ["general"])
            self.assertIsNone(row["license"])

    def test_workspace_factory_injects_localai_api_key_into_chat_adapter(self):
        with tempfile.TemporaryDirectory() as temp:
            app = build_application({
                "SAQLAIN_DATA_DIR": temp,
                "SAQLAIN_API_TOKEN": "K" * 48,
                "SAQLAIN_ACTOR_ID": "user:owner",
                "SAQLAIN_LOCAL_MODEL_ENABLED": "1",
                "SAQLAIN_LOCAL_MODEL_PROVIDER": "LocalAI",
                "SAQLAIN_LOCAL_MODEL_ID": "localai-chat",
                "SAQLAIN_LOCAL_MODEL_NAME": "gemma-4-e2b-it-qat-q4_0",
                "SAQLAIN_LOCAL_MODEL_ENDPOINT": "http://localai:8080/v1",
                "LOCALAI_API_KEY": "localai-secret",
            })
            self.assertEqual(
                app.coordinator.model_adapters["localai-chat"].api_key,
                "localai-secret",
            )

    def test_workspace_api_exposes_registered_local_model(self):
        with tempfile.TemporaryDirectory() as temp:
            token = "L" * 48
            app = build_application({
                "SAQLAIN_DATA_DIR": temp,
                "SAQLAIN_API_TOKEN": token,
                "SAQLAIN_ACTOR_ID": "user:owner",
                "SAQLAIN_LOCAL_MODEL_ENABLED": "1",
            })
            status, payload = api_request(app, token, "/mausbot/models")
            self.assertTrue(status.startswith("200"))
            self.assertEqual(payload["models"][0]["id"], "qwen3-4b-local")
            self.assertEqual(payload["models"][0]["data_policy"], "local")


    def test_workspace_factory_registers_local_model_for_every_api_actor(self):
        with tempfile.TemporaryDirectory() as temp:
            token_a, token_b = "A" * 48, "B" * 48
            app = build_application({
                "SAQLAIN_DATA_DIR": temp,
                "SAQLAIN_API_CREDENTIALS_JSON": json.dumps({
                    token_a: {"actor_id": "owner:a", "role": "admin"},
                    token_b: {"actor_id": "owner:b", "role": "user"},
                }),
                "SAQLAIN_LOCAL_MODEL_ENABLED": "1",
            })
            status_a, result_a = api_request(app, token_a, "/mausbot/models")
            status_b, result_b = api_request(app, token_b, "/mausbot/models")
            self.assertTrue(status_a.startswith("200"))
            self.assertTrue(status_b.startswith("200"))
            self.assertEqual(result_a["models"][0]["id"], "qwen3-4b-local")
            self.assertEqual(result_b["models"][0]["id"], "qwen3-4b-local")


if __name__ == "__main__":
    unittest.main()
