import unittest

from src.telegram.config import load_config


class TelegramConfigTests(unittest.TestCase):
    def setUp(self):
        self.valid = {
            "TELEGRAM_BOT_TOKEN": "123456:placeholder-token",
            "TELEGRAM_WEBHOOK_SECRET": "placeholder-secret",
            "TELEGRAM_ALLOWED_USER_IDS": "111222, 333444",
        }

    def test_loads_valid_configuration(self):
        config = load_config(self.valid)
        self.assertEqual(config.bot_token, "123456:placeholder-token")
        self.assertEqual(config.webhook_secret, "placeholder-secret")
        self.assertEqual(config.allowed_user_ids, {111222, 333444})

    def test_rejects_missing_token(self):
        values = dict(self.valid)
        values.pop("TELEGRAM_BOT_TOKEN")
        with self.assertRaisesRegex(ValueError, "TELEGRAM_BOT_TOKEN"):
            load_config(values)

    def test_rejects_missing_webhook_secret(self):
        values = dict(self.valid)
        values["TELEGRAM_WEBHOOK_SECRET"] = ""
        with self.assertRaisesRegex(ValueError, "TELEGRAM_WEBHOOK_SECRET"):
            load_config(values)

    def test_rejects_missing_allowlist(self):
        values = dict(self.valid)
        values["TELEGRAM_ALLOWED_USER_IDS"] = ""
        with self.assertRaisesRegex(ValueError, "TELEGRAM_ALLOWED_USER_IDS"):
            load_config(values)

    def test_rejects_non_numeric_allowlist(self):
        values = dict(self.valid)
        values["TELEGRAM_ALLOWED_USER_IDS"] = "111222,not-numeric"
        with self.assertRaises(ValueError):
            load_config(values)

    def test_rejects_overlong_webhook_secret(self):
        values = dict(self.valid)
        values["TELEGRAM_WEBHOOK_SECRET"] = "x" * 257
        with self.assertRaisesRegex(ValueError, "at most 256"):
            load_config(values)


if __name__ == "__main__":
    unittest.main()
