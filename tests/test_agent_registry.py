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

    def test_state_vocabulary(self):
        self.assertEqual(VALID_STATES, {"planned", "configured", "online", "offline", "error"})


if __name__ == "__main__":
    unittest.main()
