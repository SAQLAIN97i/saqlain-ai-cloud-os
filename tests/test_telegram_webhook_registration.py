import json
import unittest
from urllib.parse import parse_qs

from src.telegram.register_webhook import build_webhook_url, register_webhook


class FakeResponse:
    def __init__(self, payload):
        self.payload = json.dumps(payload).encode()
    def __enter__(self):
        return self
    def __exit__(self, *args):
        return False
    def read(self):
        return self.payload


class TelegramWebhookRegistrationTests(unittest.TestCase):
    def test_build_webhook_url_rejects_paths_and_schemes(self):
        self.assertEqual(build_webhook_url("bot.example.com"), "https://bot.example.com/telegram/webhook")
        with self.assertRaises(ValueError):
            build_webhook_url("https://bot.example.com")
        with self.assertRaises(ValueError):
            build_webhook_url("bot.example.com/path")
        with self.assertRaises(ValueError):
            build_webhook_url("bot.example.com:8443")
        with self.assertRaises(ValueError):
            build_webhook_url("bad host.example.com")

    def test_register_sets_secret_and_verifies_returned_webhook_url(self):
        calls = []
        def fake_open(request, timeout):
            calls.append(request)
            if request.full_url.endswith("/setWebhook"):
                return FakeResponse({"ok": True, "result": True})
            return FakeResponse({"ok": True, "result": {"url": "https://bot.example.com/telegram/webhook"}})
        info = register_webhook(
            "123456:abcdefghijklmnopqrstuvwxyz", "Secret_123-abc",
            "bot.example.com", http_open=fake_open,
        )
        self.assertEqual(info["url"], "https://bot.example.com/telegram/webhook")
        self.assertEqual(len(calls), 2)
        form = parse_qs(calls[0].data.decode())
        self.assertEqual(form["secret_token"], ["Secret_123-abc"])
        self.assertEqual(form["url"], ["https://bot.example.com/telegram/webhook"])
        self.assertNotIn("abcdefghijklmnopqrstuvwxyz", repr(info))

    def test_register_rejects_invalid_secret_before_network_call(self):
        called = []
        with self.assertRaises(ValueError):
            register_webhook("123456:abcdefghijklmnopqrstuvwxyz", "bad secret", "bot.example.com",
                             http_open=lambda *args, **kwargs: called.append(True))
        self.assertEqual(called, [])


if __name__ == "__main__":
    unittest.main()
