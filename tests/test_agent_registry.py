import tempfile
import unittest
from pathlib import Path

from src.agents.registry import AgentRegistry, VALID_STATES


class AgentRegistryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.registry = AgentRegistry(Path(self.temp.name) / "agents.json")

    def tearDown(self):
        self.temp.cleanup()

    def test_registers_planned_agent(self):
        agent = self.registry.register("research", "Research Agent", "Web research", "mcp")
        self.assertEqual(agent["state"], "planned")
        self.assertEqual(self.registry.list_agents()[0]["id"], "research")

    def test_rejects_duplicate_id(self):
        self.registry.register("research", "Research Agent", "Web research")
        with self.assertRaises(ValueError):
            self.registry.register("research", "Other", "Other")

    def test_updates_health_state(self):
        self.registry.register("browser", "Browser Agent", "Browser tasks")
        updated = self.registry.update_state("browser", "online", "2026-12-06T00:00:00+00:00")
        self.assertEqual(updated["state"], "online")
        self.assertEqual(updated["last_health_check"], "2026-12-06T00:00:00+00:00")

    def test_rejects_invalid_state(self):
        with self.assertRaises(ValueError):
            self.registry.update_state("browser", "executing")

    def test_unknown_agent(self):
        self.assertIsNone(self.registry.update_state("missing", "offline"))

    def test_agent_records_are_isolated_by_owner(self):
        alice = self.registry.register("research", "Alice Research", "Research", owner_id="user:alice")
        bob = self.registry.register("research", "Bob Research", "Research", owner_id="user:bob")
        self.assertEqual(alice["id"], bob["id"])
        self.assertEqual(alice["owner_id"], "user:alice")
        self.assertEqual(bob["owner_id"], "user:bob")
        self.assertEqual([row["name"] for row in self.registry.list_agents(owner_id="user:alice")],
                         ["Alice Research"])
        self.assertEqual([row["name"] for row in self.registry.list_agents(owner_id="user:bob")],
                         ["Bob Research"])
        self.assertEqual(self.registry.list_agents(owner_id="user:carol"), [])

    def test_agent_state_update_is_owner_scoped(self):
        self.registry.register("research", "Alice Research", "Research", owner_id="user:alice")
        self.assertIsNone(self.registry.update_state("research", "online", owner_id="user:bob"))
        self.assertEqual(self.registry.list_agents(owner_id="user:alice")[0]["state"], "planned")

    def test_legacy_agents_are_not_visible_to_user_tenants(self):
        self.registry.register("legacy", "Legacy Agent", "Internal")
        self.assertEqual(self.registry.list_agents(owner_id="user:alice"), [])
        self.assertEqual(self.registry.list_agents(owner_id="system:legacy")[0]["id"], "legacy")

    def test_state_vocabulary(self):
        self.assertEqual(VALID_STATES, {"planned", "configured", "online", "offline", "error"})


if __name__ == "__main__":
    unittest.main()
