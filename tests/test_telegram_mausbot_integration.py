import io
import json
import tempfile
import unittest
from pathlib import Path

from src.deployment.telegram_mausbot_webhook import build_application


class TelegramMausBotWebhookAppTests(unittest.TestCase):
    def build(self, root, extra=None):
        env = {
            "SAQLAIN_DATA_DIR": str(Path(root) / "data"),
            "SAQLAIN_ACTOR_ID": "user:alice",
            "TELEGRAM_BOT_TOKEN": "123456:test-token",
            "TELEGRAM_WEBHOOK_SECRET": "test-webhook-secret",
            "TELEGRAM_ALLOWED_USER_IDS": "111222",
            "TELEGRAM_ACTOR_MAP_JSON": '{"111222":"user:alice"}',
        }
        env.update(extra or {})
        return build_application(env)

    def request(self, app, method, path, body=b"", secret=""):
        environ = {
            "REQUEST_METHOD": method,
            "PATH_INFO": path,
            "CONTENT_LENGTH": str(len(body)),
            "wsgi.input": io.BytesIO(body),
            "HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN": secret,
        }
        captured = {}
        def start(status, headers):
            captured["status"] = status
            captured["headers"] = dict(headers)
        payload = b"".join(app(environ, start))
        return captured["status"], json.loads(payload.decode("utf-8"))

    def test_builds_authenticated_webhook_and_rejects_bad_secret(self):
        with tempfile.TemporaryDirectory() as root:
            app = self.build(root)
            status, body = self.request(
                app, "POST", "/telegram/webhook",
                json.dumps({"message": {"from": {"id": 111222}, "chat": {"id": 111222, "type": "private"}, "text": "/help"}}).encode(),
                secret="wrong",
            )
            self.assertEqual(status, "401 Unauthorized")
            self.assertEqual(body["error"], "unauthorized")

    def test_requires_exact_actor_mapping_for_allowlist(self):
        with tempfile.TemporaryDirectory() as root:
            with self.assertRaisesRegex(ValueError, "map every and only"):
                self.build(root, {"TELEGRAM_ALLOWED_USER_IDS": "111222,333444"})

    def test_route_and_method_are_restricted(self):
        with tempfile.TemporaryDirectory() as root:
            app = self.build(root)
            status, body = self.request(app, "GET", "/telegram/webhook")
            self.assertEqual(status, "405 Method Not Allowed")
            status, body = self.request(app, "POST", "/not-telegram")
            self.assertEqual(status, "404 Not Found")


if __name__ == "__main__":
    unittest.main()
