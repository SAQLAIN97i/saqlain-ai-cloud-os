import json
import unittest
from unittest.mock import Mock

from src.telegram.webhook import process_webhook


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return json.dumps(self.payload).encode("utf-8")


class TelegramWebhookTests(unittest.TestCase):
    def setUp(self):
        self.headers = {"X-Telegram-Bot-Api-Secret-Token": "secret-value"}
        self.update = {
            "message": {
                "from": {"id": 111222},
                "chat": {"id": 333444},
                "text": "/start",
            }
        }

    def test_rejects_wrong_webhook_secret(self):
        status, result = process_webhook(
            {"X-Telegram-Bot-Api-Secret-Token": "wrong"},
            json.dumps(self.update).encode(),
            bot_token="test-token",
            webhook_secret="secret-value",
            allowed_user_ids={111222},
        )
        self.assertEqual(status, 401)
        self.assertFalse(result["ok"])

    def test_rejects_invalid_json(self):
        status, result = process_webhook(
            self.headers,
            b"{bad json",
            bot_token="test-token",
            webhook_secret="secret-value",
            allowed_user_ids={111222},
        )
        self.assertEqual(status, 400)
        self.assertEqual(result["error"], "invalid_json")

    def test_ignores_unauthorized_sender_without_calling_telegram(self):
        http_open = Mock()
        status, result = process_webhook(
            self.headers,
            json.dumps(self.update).encode(),
            bot_token="test-token",
            webhook_secret="secret-value",
            allowed_user_ids={999999},
            http_open=http_open,
        )
        self.assertEqual(status, 200)
        self.assertTrue(result["ignored"])
        http_open.assert_not_called()

    def test_authorized_sender_gets_reply(self):
        http_open = Mock(return_value=FakeResponse({"ok": True}))
        status, result = process_webhook(
            self.headers,
            json.dumps(self.update).encode(),
            bot_token="test-token",
            webhook_secret="secret-value",
            allowed_user_ids={111222},
            http_open=http_open,
        )
        self.assertEqual(status, 200)
        self.assertTrue(result["replied"])
        request = http_open.call_args.args[0]
        sent_payload = json.loads(request.data.decode())
        self.assertEqual(sent_payload["chat_id"], 333444)
        self.assertEqual(request.full_url, "https://api.telegram.org/bottest-token/sendMessage")

    def test_uses_injected_mausbot_update_handler(self):
        http_open = Mock(return_value=FakeResponse({"ok": True}))
        handler = Mock(return_value={"chat_id": 333444, "text": "MausBot reply"})
        status, result = process_webhook(
            self.headers, json.dumps(self.update).encode(),
            bot_token="test-token", webhook_secret="secret-value",
            allowed_user_ids={111222}, http_open=http_open,
            update_handler=handler,
        )
        self.assertEqual(status, 200)
        handler.assert_called_once()
        sent = json.loads(http_open.call_args.args[0].data.decode())
        self.assertEqual(sent["text"], "MausBot reply")

    def test_update_handler_failure_is_not_leaked(self):
        status, result = process_webhook(
            self.headers, json.dumps(self.update).encode(),
            bot_token="test-token", webhook_secret="secret-value",
            allowed_user_ids={111222},
            update_handler=Mock(side_effect=RuntimeError("secret failure")),
        )
        self.assertEqual(status, 500)
        self.assertEqual(result["error"], "update_handler_failed")

    def test_missing_bot_token_is_not_configured(self):
        status, result = process_webhook(
            self.headers,
            json.dumps(self.update).encode(),
            bot_token="",
            webhook_secret="secret-value",
            allowed_user_ids={111222},
        )
        self.assertEqual(status, 503)
        self.assertEqual(result["error"], "bot_not_configured")


if __name__ == "__main__":
    unittest.main()
