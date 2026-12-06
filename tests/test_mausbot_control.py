import tempfile
import unittest
from pathlib import Path

from src.mausbot.control import (
    AGENT_CATALOG, MODEL_CATALOG, MausBotCoordinator, MausBotRegistry, SQLitePlanStore,
)


class EchoAdapter:
    def execute(self, payload, context):
        return {"echo": payload.get("prompt"), "owner_id": context["owner_id"]}


class MausBotControlTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.registry = MausBotRegistry(Path(self.temp.name) / "mausbot.json")
        self.registry.register_agent(
            "opencode", "OpenCode", "opencode", "cli_adapter",
            ["coding", "repository"], owner_id="alice", requires_approval=True,
        )
        self.registry.register_agent(
            "research", "Research Agent", "research", "mcp",
            ["research", "browser"], owner_id="alice", priority=50,
        )
        self.registry.register_model(
            "qwen-local", "vllm", "Qwen/Qwen3-Coder", ["coding", "reasoning"],
            owner_id="alice", endpoint="http://127.0.0.1:8000/v1",
        )
        self.registry.register_model(
            "remote-fast", "compatible", "remote/model", ["coding", "reasoning"],
            owner_id="alice", data_policy="remote",
            endpoint="https://models.example/v1", priority=1,
        )

    def tearDown(self):
        self.temp.cleanup()

    def test_catalog_includes_opencode_and_multiple_agent_and_model_families(self):
        self.assertIn("opencode", AGENT_CATALOG)
        self.assertIn("openhands", AGENT_CATALOG)
        self.assertIn("hermes", AGENT_CATALOG)
        self.assertIn("qwen-omni", MODEL_CATALOG)
        self.assertIn("wan", MODEL_CATALOG)

    def test_agent_routing_requires_capability_and_owner(self):
        coordinator = MausBotCoordinator(self.registry)
        plan = coordinator.plan("Fix code", ["coding"], owner_id="alice")
        self.assertEqual(plan["agent"]["id"], "opencode")
        with self.assertRaises(LookupError):
            coordinator.plan("Fix code", ["coding"], owner_id="bob")

    def test_model_router_prefers_local_even_if_remote_has_higher_priority(self):
        coordinator = MausBotCoordinator(self.registry)
        plan = coordinator.plan(
            "Fix code", ["coding"], owner_id="alice",
            model_capabilities=["coding", "reasoning"],
        )
        self.assertEqual(plan["model"]["id"], "qwen-local")

    def test_remote_model_requires_consent_and_private_data_never_routes_remote(self):
        coordinator = MausBotCoordinator(self.registry)
        with self.assertRaises(LookupError):
            coordinator.plan("Fix code", ["coding"], owner_id="alice",
                             model_capabilities=["coding"], requested_model="remote-fast")
        with self.assertRaises(LookupError):
            coordinator.plan("Fix code", ["coding"], owner_id="alice",
                             model_capabilities=["coding"], requested_model="remote-fast",
                             allow_remote=True, data_classification="private")
        plan = coordinator.plan("Fix code", ["coding"], owner_id="alice",
                                model_capabilities=["coding"], requested_model="remote-fast",
                                allow_remote=True, data_classification="internal")
        self.assertEqual(plan["model"]["id"], "remote-fast")

    def test_write_and_agent_policy_require_approval(self):
        coordinator = MausBotCoordinator(self.registry)
        plan = coordinator.plan("Edit code", ["coding"], owner_id="alice", risk="write")
        self.assertTrue(plan["approval_required"])
        self.assertEqual(coordinator.execute(plan, {"prompt": "change"} )["status"], "waiting_approval")

    def test_injected_adapter_executes_only_after_approval(self):
        coordinator = MausBotCoordinator(
            self.registry, {"opencode": EchoAdapter()},
            approval_verifier=lambda plan: True,
        )
        plan = coordinator.plan("Edit code", ["coding"], owner_id="alice", risk="write")
        result = coordinator.execute(plan, {"prompt": "hello"})
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["result"]["echo"], "hello")
        self.assertEqual(result["result"]["owner_id"], "alice")

    def test_missing_adapter_fails_closed(self):
        coordinator = MausBotCoordinator(self.registry, approval_verifier=lambda plan: True)
        plan = coordinator.plan("Edit code", ["coding"], owner_id="alice")
        result = coordinator.execute(plan, {"prompt": "hello"})
        self.assertEqual(result["status"], "adapter_unavailable")

    def test_modified_or_replayed_plan_is_rejected(self):
        coordinator = MausBotCoordinator(self.registry, {"opencode": EchoAdapter()}, approval_verifier=lambda plan: True)
        plan = coordinator.plan("Edit code", ["coding"], owner_id="alice")
        tampered = dict(plan, owner_id="bob")
        with self.assertRaises(ValueError):
            coordinator.execute(tampered, {})
        coordinator.execute(plan, {})
        with self.assertRaises(ValueError):
            coordinator.execute(plan, {})

    def test_agent_health_and_enabled_state_gate_execution(self):
        coordinator = MausBotCoordinator(
            self.registry, {"opencode": EchoAdapter()},
            approval_verifier=lambda plan: True,
        )
        plan = coordinator.plan("Edit code", ["coding"], owner_id="alice")
        self.registry.update_agent_state("opencode", "offline", owner_id="alice")
        self.assertEqual(coordinator.execute(plan, {})["status"], "agent_unavailable")

    def test_registry_persists_and_is_owner_scoped(self):
        self.registry.register_model("alice-model", "local", "test", ["general"], owner_id="alice")
        reopened = MausBotRegistry(self.registry.path)
        self.assertEqual(len(reopened.list_agents("alice")), 2)
        self.assertEqual(reopened.list_agents("bob"), [])
        self.assertEqual(len(reopened.list_models("alice")), 3)
        self.assertEqual(reopened.list_models("bob"), [])

    def test_rejects_non_loopback_local_endpoint_and_insecure_remote_endpoint(self):
        with self.assertRaises(ValueError):
            self.registry.register_model("bad-local", "vllm", "x", ["general"],
                                         endpoint="https://public.example", data_policy="local")
        with self.assertRaises(ValueError):
            self.registry.register_model("bad-remote", "api", "x", ["general"],
                                         endpoint="http://models.example", data_policy="remote")

    def test_duplicate_and_invalid_registration_rejected(self):
        with self.assertRaises(ValueError):
            self.registry.register_agent("opencode", "Duplicate", "opencode", "cli", ["coding"], owner_id="alice")
        with self.assertRaises(ValueError):
            self.registry.register_model("bad", "provider", "model", ["UPPERCASE"])


    def test_plan_survives_coordinator_restart_and_is_single_use(self):
        path = Path(self.temp.name) / "plans.sqlite3"
        first = MausBotCoordinator(self.registry, {"opencode": EchoAdapter()}, approval_verifier=lambda plan: True, plan_store=SQLitePlanStore(path))
        plan = first.plan("Edit code", ["coding"], owner_id="alice")
        second = MausBotCoordinator(self.registry, {"opencode": EchoAdapter()}, approval_verifier=lambda plan: True, plan_store=SQLitePlanStore(path))
        self.assertEqual(second.execute(plan, {"prompt": "restart-safe"})["result"]["echo"], "restart-safe")
        with self.assertRaises(ValueError):
            first.execute(plan, {"prompt": "replay"})

    def test_plan_store_scopes_plan_reads_by_owner(self):
        store = SQLitePlanStore(Path(self.temp.name) / "plans.sqlite3")
        plan = MausBotCoordinator(self.registry, plan_store=store).plan("Read code", ["coding"], owner_id="alice")
        self.assertIsNone(store.get(plan["plan_id"], "bob"))
        self.assertIsNotNone(store.get(plan["plan_id"], "alice"))

    def test_adapter_failure_is_durably_marked_failed(self):
        class FailingAdapter:
            def execute(self, payload, context):
                raise RuntimeError("worker crashed")
        path = Path(self.temp.name) / "plans.sqlite3"
        store = SQLitePlanStore(path)
        coordinator = MausBotCoordinator(self.registry, {"opencode": FailingAdapter()}, approval_verifier=lambda plan: True, plan_store=store)
        plan = coordinator.plan("Edit code", ["coding"], owner_id="alice")
        with self.assertRaisesRegex(RuntimeError, "worker crashed"):
            coordinator.execute(plan, {})
        self.assertEqual(SQLitePlanStore(path).get(plan["plan_id"], "alice")["store_status"], "failed")
        with self.assertRaises(ValueError):
            MausBotCoordinator(self.registry, {"opencode": EchoAdapter()}, approval_verifier=lambda plan: True, plan_store=SQLitePlanStore(path)).execute(plan, {})

    def test_registry_file_is_private_on_posix(self):
        if __import__("os").name == "posix":
            self.registry.register_agent("private", "Private", "test", "test", ["general"], owner_id="alice")
            mode = self.registry.path.stat().st_mode & 0o777
            self.assertEqual(mode, 0o600)


if __name__ == "__main__":
    unittest.main()
