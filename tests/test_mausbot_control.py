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

    def test_caller_context_cannot_override_trusted_execution_identity(self):
        class ContextAdapter:
            def __init__(self):
                self.context = None
            def execute(self, payload, context):
                self.context = dict(context)
                return {"ok": True}

        adapter = ContextAdapter()
        coordinator = MausBotCoordinator(\n            self.registry, {"opencode": adapter}, approval_verifier=lambda plan: True,\n        )
        plan = coordinator.plan("Read code", ["coding"], owner_id="alice")
        result = coordinator.execute(plan, {}, context={
            "owner_id": "bob",
            "agent_id": "research",
            "plan_id": "forged-plan",
            "data_classification": "public",
            "model": {"id": "unapproved-model"},
            "trace_id": "trace-123",
        })
        self.assertEqual(result["status"], "completed")
        self.assertEqual(adapter.context["owner_id"], "alice")
        self.assertEqual(adapter.context["agent_id"], "opencode")
        self.assertEqual(adapter.context["plan_id"], plan["plan_id"])
        self.assertEqual(adapter.context["data_classification"], "internal")
        self.assertIsNone(adapter.context["model"])
        self.assertEqual(adapter.context["trace_id"], "trace-123")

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


    def test_workflow_plan_orders_dependencies_and_persists_parent_and_children(self):
        coordinator = MausBotCoordinator(self.registry)
        workflow = coordinator.plan_workflow("Research then implement", [
            {"id": "implement", "task": "Implement the result", "required_capabilities": ["coding"],
             "requested_agent": "opencode", "depends_on": ["research"]},
            {"id": "research", "task": "Research the topic", "required_capabilities": ["research"],
             "requested_agent": "research"},
        ], owner_id="alice")
        self.assertEqual([step["step_id"] for step in workflow["steps"]], ["research", "implement"])
        self.assertTrue(workflow["approval_required"])
        self.assertEqual(coordinator.plan_store.get(workflow["plan_id"], "alice")["store_status"], "planned")
        for step in workflow["steps"]:
            self.assertIsNotNone(coordinator.plan_store.get(step["plan"]["plan_id"], "alice"))

    def test_workflow_executes_in_dependency_order_and_passes_prior_results(self):
        class RecordingAdapter:
            def __init__(self):
                self.calls = []
            def execute(self, payload, context):
                self.calls.append((dict(payload), dict(context)))
                return {"output": payload.get("prompt"), "step": context.get("step_id")}
        research = RecordingAdapter()
        coding = RecordingAdapter()
        coordinator = MausBotCoordinator(
            self.registry, {"research": research, "opencode": coding},
            approval_verifier=lambda plan: True,
        )
        workflow = coordinator.plan_workflow("Research then implement", [
            {"id": "implement", "task": "Implement", "required_capabilities": ["coding"],
             "requested_agent": "opencode", "depends_on": ["research"]},
            {"id": "research", "task": "Research", "required_capabilities": ["research"],
             "requested_agent": "research"},
        ], owner_id="alice")
        result = coordinator.execute_workflow(workflow, {
            "research": {"prompt": "find evidence"},
            "implement": {"prompt": "write code"},
        })
        self.assertEqual(result["status"], "completed")
        self.assertEqual(len(research.calls), 1)
        self.assertEqual(len(coding.calls), 1)
        dependency = coding.calls[0][1]["dependency_results"]["research"]
        self.assertEqual(dependency["result"]["output"], "find evidence")
        self.assertEqual(coordinator.plan_store.get(workflow["plan_id"], "alice")["store_status"], "completed")

    def test_workflow_preflights_all_approvals_before_any_agent_runs(self):
        class RecordingAdapter:
            def __init__(self):
                self.calls = 0
            def execute(self, payload, context):
                self.calls += 1
                return {"ok": True}
        research = RecordingAdapter()
        coding = RecordingAdapter()
        coordinator = MausBotCoordinator(
            self.registry, {"research": research, "opencode": coding},
            approval_verifier=lambda plan: False,
        )
        workflow = coordinator.plan_workflow("Research then implement", [
            {"id": "research", "task": "Research", "required_capabilities": ["research"],
             "requested_agent": "research"},
            {"id": "implement", "task": "Implement", "required_capabilities": ["coding"],
             "requested_agent": "opencode", "depends_on": ["research"]},
        ], owner_id="alice")
        result = coordinator.execute_workflow(workflow)
        self.assertEqual(result["status"], "waiting_approval")
        self.assertEqual(result["step_id"], "implement")
        self.assertEqual(research.calls + coding.calls, 0)
        self.assertEqual(coordinator.plan_store.get(workflow["plan_id"], "alice")["store_status"], "planned")

    def test_workflow_survives_coordinator_restart_and_cannot_be_replayed(self):
        path = Path(self.temp.name) / "workflow-plans.sqlite3"
        first = MausBotCoordinator(
            self.registry, {"research": EchoAdapter(), "opencode": EchoAdapter()},
            approval_verifier=lambda plan: True, plan_store=SQLitePlanStore(path),
        )
        workflow = first.plan_workflow("Research then implement", [
            {"id": "research", "task": "Research", "required_capabilities": ["research"],
             "requested_agent": "research"},
            {"id": "implement", "task": "Implement", "required_capabilities": ["coding"],
             "requested_agent": "opencode", "depends_on": ["research"]},
        ], owner_id="alice")
        second = MausBotCoordinator(
            self.registry, {"research": EchoAdapter(), "opencode": EchoAdapter()},
            approval_verifier=lambda plan: True, plan_store=SQLitePlanStore(path),
        )
        self.assertEqual(second.execute_workflow(workflow)["status"], "completed")
        with self.assertRaises(ValueError):
            first.execute_workflow(workflow)

    def test_workflow_rejects_cycles_and_unknown_dependencies(self):
        coordinator = MausBotCoordinator(self.registry)
        with self.assertRaisesRegex(ValueError, "cycle"):
            coordinator.plan_workflow("Cycle", [
                {"id": "a", "task": "A", "required_capabilities": ["coding"], "depends_on": ["b"]},
                {"id": "b", "task": "B", "required_capabilities": ["coding"], "depends_on": ["a"]},
            ], owner_id="alice")
        with self.assertRaisesRegex(ValueError, "unknown dependency"):
            coordinator.plan_workflow("Missing", [
                {"id": "a", "task": "A", "required_capabilities": ["coding"], "depends_on": ["missing"]},
            ], owner_id="alice")


    def test_registry_accepts_trusted_compose_llama_service_for_local_model(self):
        row = self.registry.register_model(
            "qwen-compose", "llama.cpp", "Qwen/Qwen3-4B-GGUF:Q4_K_M",
            ["general", "coding"], owner_id="alice",
            endpoint="http://llama:8080/v1", license="Apache-2.0",
        )
        self.assertEqual(row["data_policy"], "local")
        self.assertEqual(row["endpoint"], "http://llama:8080/v1")

    def test_registry_file_is_private_on_posix(self):
        if __import__("os").name == "posix":
            self.registry.register_agent("private", "Private", "test", "test", ["general"], owner_id="alice")
            mode = self.registry.path.stat().st_mode & 0o777
            self.assertEqual(mode, 0o600)


if __name__ == "__main__":
    unittest.main()
