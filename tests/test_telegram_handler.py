import unittest

from src.telegram.handler import (
    ACKNOWLEDGEMENT,
    handle_update,
    parse_allowed_user_ids,
)


class TelegramHandlerTests(unittest.TestCase):
    def setUp(self):
        self.update = {
            "update_id": 123,
            "message": {
                "from": {"id": 111222},
                "chat": {"id": 333444},
                "text": "/start",
            },
        }

    def test_authorized_user_gets_acknowledgement(self):
        result = handle_update(self.update, {111222})
        self.assertEqual(
            result,
            {"chat_id": 333444, "text": ACKNOWLEDGEMENT},
        )

    def test_unauthorized_user_is_ignored(self):
        self.assertIsNone(handle_update(self.update, {999999}))

    def test_non_message_update_is_ignored(self):
        self.assertIsNone(handle_update({"update_id": 7}, {111222}))

    def test_message_without_text_is_ignored(self):
        update = {
            "message": {
                "from": {"id": 111222},
                "chat": {"id": 333444},
            }
        }
        self.assertIsNone(handle_update(update, {111222}))

    def test_invalid_sender_id_is_ignored(self):
        update = {
            "message": {
                "from": {"id": "111222"},
                "chat": {"id": 333444},
                "text": "hello",
            }
        }
        self.assertIsNone(handle_update(update, {111222}))

    def test_parse_allowed_ids(self):
        self.assertEqual(
            parse_allowed_user_ids("111222, 333444"),
            {111222, 333444},
        )

    def test_parse_rejects_non_numeric_id(self):
        with self.assertRaises(ValueError):
            parse_allowed_user_ids("111222,not-a-number")


if __name__ == "__main__":
    unittest.main()
