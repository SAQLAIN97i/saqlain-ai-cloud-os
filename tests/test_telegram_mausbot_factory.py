import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.deployment.telegram_mausbot import build_handler
from src.telegram.config import TelegramConfig


class TelegramMausBotFactoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / "data"
        self.config = TelegramConfig("bot-token", "webhook-secret", {111, 222})

    def tearDown(self):
        self.temp.cleanup()

    def test_single_owner_mapping_uses_shared_actor_id(self):
        with patch.dict(os.environ, {
            "SAQLAIN_DATA_DIR": str(self.root),
            "SAQLAIN_ACTOR_ID": "user:alice",
        }, clear=True):
            handler = build_handler(self.config)
        reply = handler.handle_update({
            "message": {"from": {"id": 111}, "chat": {"id": 111, "type": "private"}, "text": "/help"}
        })
        self.assertIn("/task", reply["text"])
        self.assertEqual(handler.owner_by_telegram_user, {111: "user:alice", 222: "user:alice"})
        self.assertIsNotNone(handler.media_assets)
        self.assertIsNotNone(handler.perception_service)

    def test_explicit_multi_owner_mapping(self):
        with patch.dict(os.environ, {
            "SAQLAIN_DATA_DIR": str(self.root),
            "TELEGRAM_ACTOR_MAP_JSON": '{"111":"user:alice","222":"user:bob"}',
        }, clear=True):
            handler = build_handler(self.config)
        self.assertEqual(handler.owner_by_telegram_user, {111: "user:alice", 222: "user:bob"})


    def test_uses_same_persistent_media_and_plan_paths_as_workspace(self):
        media_root = self.root / "shared-media"
        plan_path = self.root / "shared-plans.sqlite3"
        with patch.dict(os.environ, {
            "SAQLAIN_DATA_DIR": str(self.root),
            "SAQLAIN_ACTOR_ID": "user:alice",
            "MEDIA_ASSETS_ROOT": str(media_root),
            "MAUSBOT_PLAN_STORE_PATH": str(plan_path),
        }, clear=True):
            handler = build_handler(TelegramConfig("bot-token", "secret", {111}))
        self.assertEqual(handler.media_assets.root, media_root.resolve())
        self.assertEqual(handler.coordinator.plan_store.path, str(plan_path))

    def test_localai_chat_model_is_registered_for_each_telegram_owner(self):
        class FakeLocalAI:
            def __init__(self, endpoint, model_name, **kwargs):
                self.api_key = kwargs.get("api_key")

            def complete(self, messages, **kwargs):
                return {"text": "LocalAI Telegram response", "model": "fake-localai"}

        with patch.dict(os.environ, {
            "SAQLAIN_DATA_DIR": str(self.root),
            "TELEGRAM_ACTOR_MAP_JSON": '{"111":"user:alice","222":"user:bob"}',
            "SAQLAIN_LOCAL_MODEL_ENABLED": "1",
            "SAQLAIN_LOCAL_MODEL_PROVIDER": "LocalAI",
            "SAQLAIN_LOCAL_MODEL_ID": "localai-chat",
            "LOCALAI_API_KEY": "localai-secret",
        }, clear=True), patch(
            "src.deployment.telegram_mausbot.OpenAICompatibleChatAdapter", FakeLocalAI,
        ):
            handler = build_handler(self.config)
        self.assertEqual(
            handler.registry.list_models("user:alice")[0]["endpoint"],
            "http://localai:8080/v1",
        )
        self.assertEqual(
            handler.registry.list_models("user:bob")[0]["id"],
            "localai-chat",
        )
        self.assertEqual(
            handler.coordinator.model_adapters["localai-chat"].api_key,
            "localai-secret",
        )
        reply = handler.handle_update({
            "message": {"from": {"id": 111}, "chat": {"id": 111, "type": "private"}, "text": "/chat hello"}
        })
        self.assertEqual(reply["text"], "LocalAI Telegram response")

    def test_mapping_must_cover_exact_allowlist(self):
        with patch.dict(os.environ, {
            "SAQLAIN_DATA_DIR": str(self.root),
            "TELEGRAM_ACTOR_MAP_JSON": '{"111":"user:alice"}',
        }, clear=True):
            with self.assertRaises(ValueError):
                build_handler(self.config)


if __name__ == "__main__":
    unittest.main()
