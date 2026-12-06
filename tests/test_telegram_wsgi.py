"""Tests for the Telegram WSGI webhook adapter."""
import io
import json
import unittest
from unittest.mock import Mock

from src.telegram.config import TelegramConfig
from src.telegram.wsgi import create_app


class FakeResponse:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return b'{"ok":true}'


class TelegramWSGITests(unittest.TestCase):
    def setUp(self):
        self.config = TelegramConfig("bot-token", "secret", {123})
        self.update = {"message": {
            "from": {"id": 123}, "chat": {"id": 456}, "text": "/start"
        }}

    def request(self, app, path="/telegram/webhook", method="POST",
                payload=None, headers=None):
        body = payload if isinstance(payload, bytes) else json.dumps(
            self.update if payload is None else payload
        ).encode()
        environ = {
            "REQUEST_METHOD": method, "PATH_INFO": path,
            "CONTENT_LENGTH": str(len(body)), "wsgi.input": io.BytesIO(body),
        }
        for key, value in (headers or {}).items():
            environ["HTTP_" + key.upper().replace("-", "_")] = value
        captured = {}
        def start_response(status, response_headers):
            captured["status"] = status
            captured["headers"] = dict(response_headers)
        result = b"".join(app(environ, start_response))
        return captured, json.loads(result.decode())

    def test_health_and_readiness(self):
        app = create_app(self.config)
        health, body = self.request(app, "/health", "GET")
        self.assertEqual(health["status"], "200 OK")
        self.assertTrue(body["ok"])
        ready, _ = self.request(create_app(None), "/ready", "GET")
        self.assertEqual(ready["status"], "503 Service Unavailable")

    def test_authorized_webhook_calls_existing_handler(self):
        http_open = Mock(return_value=FakeResponse())
        app = create_app(self.config, http_open=http_open)
        response, body = self.request(
            app, headers={"X-Telegram-Bot-Api-Secret-Token": "secret"}
        )
        self.assertEqual(response["status"], "200 OK")
        self.assertTrue(body["replied"])
        self.assertEqual(http_open.call_count, 1)

    def test_custom_mausbot_update_handler_is_injected(self):
        http_open = Mock(return_value=FakeResponse())
        handler = Mock(return_value={"chat_id": 456, "text": "MausBot is ready"})
        app = create_app(self.config, http_open=http_open, update_handler=handler)
        response, body = self.request(
            app, headers={"X-Telegram-Bot-Api-Secret-Token": "secret"}
        )
        self.assertEqual(response["status"], "200 OK")
        handler.assert_called_once()
        sent = json.loads(http_open.call_args.args[0].data.decode())
        self.assertEqual(sent["text"], "MausBot is ready")

    def test_missing_or_wrong_secret_is_rejected(self):
        app = create_app(self.config, http_open=Mock())
        response, body = self.request(app)
        self.assertEqual(response["status"], "401 Unauthorized")
        self.assertEqual(body["error"], "unauthorized")

    def test_body_size_is_checked_before_reading(self):
        app = create_app(self.config, max_body_bytes=8)
        response, body = self.request(app, payload=b"x" * 9)
        self.assertEqual(response["status"], "413 Payload Too Large")
        self.assertEqual(body["error"], "body_too_large")

    def test_unknown_routes_and_methods_are_rejected(self):
        app = create_app(self.config)
        response, _ = self.request(app, "/wrong")
        self.assertEqual(response["status"], "404 Not Found")
        response, _ = self.request(app, method="GET")
        self.assertEqual(response["status"], "405 Method Not Allowed")

    def test_unconfigured_app_fails_closed(self):
        response, body = self.request(create_app(None))
        self.assertEqual(response["status"], "503 Service Unavailable")
        self.assertEqual(body["error"], "telegram_not_configured")


if __name__ == "__main__":
    unittest.main()
