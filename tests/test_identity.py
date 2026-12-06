import unittest

from src.auth.identity import Actor, TokenAuthenticator


class IdentityTests(unittest.TestCase):
    def setUp(self):
        self.alice = Actor("user:alice")
        self.bob = Actor("user:bob")
        self.auth = TokenAuthenticator({
            "a" * 40: self.alice,
            "b" * 40: self.bob,
        })

    def test_resolves_each_token_to_server_defined_actor(self):
        self.assertEqual(self.auth.authenticate("Bearer " + "a" * 40), self.alice)
        self.assertEqual(self.auth.authenticate("Bearer " + "b" * 40), self.bob)

    def test_rejects_unknown_or_malformed_credentials(self):
        self.assertIsNone(self.auth.authenticate("Bearer " + "x" * 40))
        self.assertIsNone(self.auth.authenticate("Basic " + "a" * 40))
        self.assertIsNone(self.auth.authenticate(""))

    def test_rejects_short_tokens(self):
        with self.assertRaises(ValueError):
            TokenAuthenticator({"short": self.alice})

    def test_rejects_invalid_actor(self):
        with self.assertRaises(ValueError):
            Actor("")

    def test_rejects_unknown_role(self):
        with self.assertRaises(ValueError):
            Actor("user:alice", "root")


if __name__ == "__main__":
    unittest.main()
