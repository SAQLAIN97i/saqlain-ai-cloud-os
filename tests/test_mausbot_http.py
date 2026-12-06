import io
import json
import tempfile
import unittest
from pathlib import Path

from src.auth.identity import Actor, TokenAuthenticator
from src.agents.registry import AgentRegistry
from src.approvals.store import ApprovalStore
from src.jobs.sqlite_queue import SQLiteJobQueue
from src.jobs.worker import Worker
from src.tasks.store import TaskStore
from src.tasks.api import create_app
from src.mausbot.control import MausBotCoordinator, MausBotRegistry, SQLitePlanStore
from src.mausbot.http import MausBotHTTPAPI


class FakeQueueAdapter:
    def execute(self, payload, heartbeat):
        return {"ok": True, "task_id": payload["task_id"]}


class MausBotHTTPAPITests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.registry = MausBotRegistry(Path(self.temp.name) / "registry.json")
        self.task_store = TaskStore(Path(self.temp.name) / "tasks.json")
        self.agent_registry = AgentRegistry(Path(self.temp.name) / "agents.json")
        self.queue = SQLiteJobQueue(Path(self.temp.name) / "jobs.sqlite3")
        self.approvals = ApprovalStore(Path(self.temp.name) / "approvals.json")
        self.plans = SQLitePlanStore(Path(self.temp.name) / "mausbot-plans.sqlite3")
        self.auth = TokenAuthenticator({
            "alice-token-0123456789abcdef0123456789": Actor("user:alice", "admin"),
            "bob-token-0123456789abcdef0123456789": Actor("user:bob", "user"),
        })
        self.app = MausBotHTTPAPI(
            lambda env, start: self._respond(start, "200 OK", {"delegated": True}),
            self.registry, MausBotCoordinator(self.registry, plan_store=self.plans),
            "unused-token", "user:default", self.auth,
            task_store=self.task_store, agent_registry=self.agent_registry,
            job_queue=self.queue, approval_store=self.approvals,
        )

    def tearDown(self):
        self.temp.cleanup()

    @staticmethod
    def _respond(start_response, status, payload):
        body = json.dumps(payload).encode()
        start_response(status, [("Content-Type", "application/json"), ("Content-Length", str(len(body)))])
        return [body]

    def request(self, method, path, token="alice-token-0123456789abcdef0123456789", payload=None):
        raw = b"" if payload is None else json.dumps(payload).encode()
        environ = {
            "REQUEST_METHOD": method, "PATH_INFO": path,
            "HTTP_AUTHORIZATION": "Bearer " + token,
            "CONTENT_LENGTH": str(len(raw)), "wsgi.input": io.BytesIO(raw),
        }
        captured = {}
        def start(status, headers):
            captured["status"] = status
            captured["headers"] = dict(headers)
        body = b"".join(self.app(environ, start))
        return captured["status"], json.loads(body.decode())

    def test_catalog_endpoint(self):
        status, body = self.request("GET", "/mausbot/catalog")
        self.assertEqual(status, "200 OK")
        self.assertIn("opencode", body["agents"])
        self.assertIn("qwen-omni", body["models"])

    def test_agent_and_model_registration_are_actor_scoped(self):
        status, agent = self.request("POST", "/mausbot/agents", payload={
            "id": "opencode", "name": "OpenCode", "adapter": "opencode",
            "protocol": "cli_adapter", "capabilities": ["coding"],
            "state": "configured",
        })
        self.assertEqual(status, "201 Created")
        self.assertEqual(agent["agent"]["owner_id"], "user:alice")
        self.request("POST", "/mausbot/models", payload={
            "id": "qwen-local", "provider": "vllm", "model_name": "Qwen Coder",
            "capabilities": ["coding"], "endpoint": "http://127.0.0.1:8000/v1",
        })
        _, alice = self.request("GET", "/mausbot/agents")
        _, bob = self.request("GET", "/mausbot/agents", token="bob-token-0123456789abcdef0123456789")
        self.assertEqual(len(alice["agents"]), 1)
        self.assertEqual(bob["agents"], [])

    def test_plan_endpoint_returns_dry_run_and_approval_requirement(self):
        self.request("POST", "/mausbot/agents", payload={
            "id": "opencode", "name": "OpenCode", "adapter": "opencode",
            "protocol": "cli_adapter", "capabilities": ["coding"],
            "state": "configured", "requires_approval": True,
        })
        self.request("POST", "/mausbot/models", payload={
            "id": "qwen-local", "provider": "vllm", "model_name": "Qwen Coder",
            "capabilities": ["coding"], "endpoint": "http://127.0.0.1:8000/v1",
        })
        status, result = self.request("POST", "/mausbot/plan", payload={
            "task": "Review this repository", "required_capabilities": ["coding"],
            "model_capabilities": ["coding"], "risk": "write",
        })
        self.assertEqual(status, "200 OK")
        self.assertEqual(result["plan"]["agent"]["id"], "opencode")
        self.assertEqual(result["plan"]["model"]["id"], "qwen-local")
        self.assertTrue(result["plan"]["approval_required"])
        self.assertIn("Plan only", result["note"])


    def test_workflow_plan_and_owner_scoped_status_endpoint(self):
        self.request("POST", "/mausbot/agents", payload={
            "id": "opencode", "name": "OpenCode", "adapter": "opencode",
            "protocol": "cli_adapter", "capabilities": ["coding"],
            "state": "configured", "requires_approval": True,
        })
        self.request("POST", "/mausbot/agents", payload={
            "id": "research", "name": "Research", "adapter": "research",
            "protocol": "mcp", "capabilities": ["research"], "state": "configured",
        })
        status, result = self.request("POST", "/mausbot/workflow/plan", payload={
            "task": "Research and implement",
            "steps": [
                {"id": "implement", "task": "Implement the result", "required_capabilities": ["coding"],
                 "requested_agent": "opencode", "depends_on": ["research"]},
                {"id": "research", "task": "Research the topic", "required_capabilities": ["research"],
                 "requested_agent": "research"},
            ],
        })
        self.assertEqual(status, "200 OK")
        workflow = result["workflow"]
        self.assertEqual([step["step_id"] for step in workflow["steps"]], ["research", "implement"])
        plan_id = workflow["plan_id"]
        status, stored = self.request("GET", f"/mausbot/plans/{plan_id}")
        self.assertEqual(status, "200 OK")
        self.assertEqual(stored["plan"]["store_status"], "planned")
        bob_status, bob = self.request("GET", f"/mausbot/plans/{plan_id}", token="bob-token-0123456789abcdef0123456789")
        self.assertEqual(bob_status, "404 Not Found")
        self.assertEqual(bob["error"], "plan_not_found")

    def test_dispatch_creates_owner_scoped_task_and_pending_approval(self):
        self.registry.register_agent(
            "hermes", "Hermes Agent", "hermes", "cli_adapter", ["general", "coding"],
            owner_id="user:alice", state="configured", requires_approval=True,
        )
        self.agent_registry.register(
            "hermes", "Hermes Agent", "General local agent", "hermes-cli",
            owner_id="user:alice",
        )
        self.agent_registry.update_state("hermes", "configured", owner_id="user:alice")
        status, result = self.request("POST", "/mausbot/dispatch", payload={
            "title": "Research project",
            "task": "Research this project and summarize its architecture",
            "required_capabilities": ["general"],
            "risk": "write",
        })
        self.assertEqual(status, "202 Accepted")
        task_id = result["task"]["id"]
        approval_id = result["approval"]["id"]
        stored = self.task_store.get_task(task_id, owner_id="user:alice")
        self.assertEqual(stored["assigned_agent_id"], "hermes")
        self.assertEqual(stored["status"], "waiting_approval")
        approval = self.approvals.get(approval_id, owner_id="user:alice")
        self.assertEqual(approval["status"], "pending")
        self.assertEqual(approval["action"], "execute_task")
        self.assertEqual(approval["summary"], f"Execute task {task_id} with agent hermes")
        plan_id = result["plan"]["plan_id"]
        self.assertEqual(approval["metadata"], {
            "mausbot_plan_id": plan_id, "task_id": task_id, "agent_id": "hermes",
        })
        self.assertEqual(self.plans.get(plan_id, "user:alice")["store_status"], "planned")
        self.assertEqual(result["plan"]["agent"]["id"], "hermes")
        self.assertIn("human must approve", result["next_step"])

        # The same authenticated workspace app handles human approval and enqueue.
        workspace_app = create_app(
            self.task_store, "unused-token", approval_store=self.approvals,
            agent_registry=self.agent_registry, authenticated_actor="user:alice",
            job_queue=self.queue, token_authenticator=self.auth,
        )
        self.app.app = workspace_app
        decision_status, decision = self.request(
            "POST", f"/approvals/{approval_id}/decision", payload={"decision": "approved"},
        )
        self.assertEqual(decision_status, "200 OK")
        self.assertEqual(decision["approval"]["status"], "approved")
        self.assertEqual(self.task_store.get_task(task_id, owner_id="user:alice")["status"], "queued")
        enqueue_status, enqueued = self.request(
            "POST", f"/tasks/{task_id}/enqueue", payload={"approval_id": approval_id, "mausbot_plan_id": "00000000-0000-4000-8000-000000000000"},
        )
        self.assertEqual(enqueue_status, "202 Accepted", f"enqueue response: {enqueued}")
        self.assertEqual(enqueued["job"]["payload"]["approval_id"], approval_id)
        self.assertEqual(enqueued["job"]["payload"]["mausbot_plan_id"], plan_id)

        worker = Worker(
            self.queue, self.agent_registry, {"hermes": FakeQueueAdapter()},
            "mausbot-api-test-worker", lease_seconds=60,
            tasks=self.task_store, mausbot_plan_store=self.plans,
        )
        completed = worker.run_once()
        self.assertEqual(completed["job"]["status"], "completed")
        self.assertEqual(self.plans.get(plan_id, "user:alice")["store_status"], "completed")
        self.assertEqual(self.task_store.get_task(task_id, owner_id="user:alice")["status"], "completed")

    def test_rejecting_mausbot_dispatch_cancels_task_without_enqueue(self):
        self.registry.register_agent(
            "hermes", "Hermes Agent", "hermes", "cli_adapter", ["general", "coding"],
            owner_id="user:alice", state="configured", requires_approval=True,
        )
        self.agent_registry.register(
            "hermes", "Hermes Agent", "General local agent", "hermes-cli",
            owner_id="user:alice",
        )
        self.agent_registry.update_state("hermes", "configured", owner_id="user:alice")
        status, result = self.request("POST", "/mausbot/dispatch", payload={
            "task": "Research this project", "required_capabilities": ["general"], "risk": "write",
        })
        self.assertEqual(status, "202 Accepted")
        task_id = result["task"]["id"]
        approval_id = result["approval"]["id"]
        workspace_app = create_app(
            self.task_store, "unused-token", approval_store=self.approvals,
            agent_registry=self.agent_registry, authenticated_actor="user:alice",
            job_queue=self.queue, token_authenticator=self.auth,
        )
        self.app.app = workspace_app
        decision_status, decision = self.request(
            "POST", f"/approvals/{approval_id}/decision", payload={"decision": "rejected"},
        )
        self.assertEqual(decision_status, "200 OK")
        self.assertEqual(decision["approval"]["status"], "rejected")
        self.assertEqual(self.task_store.get_task(task_id, owner_id="user:alice")["status"], "cancelled")
        self.assertEqual(self.queue.list_jobs(owner_id="user:alice"), [])

    def test_dispatch_routes_to_aider_worker_with_approval(self):
        self.registry.register_agent(
            "aider", "Aider", "aider", "cli_adapter", ["coding", "code_review"],
            owner_id="user:alice", state="configured", requires_approval=True,
        )
        self.agent_registry.register("aider", "Aider", "Coding agent", "aider-cli", owner_id="user:alice")
        self.agent_registry.update_state("aider", "configured", owner_id="user:alice")
        status, result = self.request("POST", "/mausbot/dispatch", payload={
            "task": "Refactor the code and add tests",
            "required_capabilities": ["coding"],
            "requested_agent": "aider",
        })
        self.assertEqual(status, "202 Accepted")
        self.assertEqual(result["plan"]["agent"]["id"], "aider")
        self.assertEqual(result["approval"]["summary"], f"Execute task {result['task']['id']} with agent aider")

    def test_dispatch_routes_to_openclaw_with_approval(self):
        self.registry.register_agent(
            "openclaw", "OpenClaw", "openclaw-http", "openai_compatible_http",
            ["general", "coding", "browser"], owner_id="user:alice",
            state="configured", requires_approval=True,
        )
        self.agent_registry.register(
            "openclaw", "OpenClaw", "General agent", "openclaw-gateway",
            owner_id="user:alice",
        )
        self.agent_registry.update_state("openclaw", "configured", owner_id="user:alice")
        status, result = self.request("POST", "/mausbot/dispatch", payload={
            "task": "Research this topic",
            "required_capabilities": ["general"],
            "requested_agent": "openclaw",
        })
        self.assertEqual(status, "202 Accepted")
        self.assertEqual(result["plan"]["agent"]["id"], "openclaw")
        self.assertEqual(result["approval"]["summary"], f"Execute task {result['task']['id']} with agent openclaw")

    def test_dispatch_routes_to_openhands_with_approval(self):
        self.registry.register_agent(
            "openhands", "OpenHands", "openhands-cli", "cli_adapter",
            ["coding", "general"], owner_id="user:alice",
            state="configured", requires_approval=True,
        )
        self.agent_registry.register(
            "openhands", "OpenHands", "Coding agent", "openhands-cli",
            owner_id="user:alice",
        )
        self.agent_registry.update_state("openhands", "configured", owner_id="user:alice")
        status, result = self.request("POST", "/mausbot/dispatch", payload={
            "task": "Implement this feature",
            "required_capabilities": ["coding"],
            "requested_agent": "openhands",
        })
        self.assertEqual(status, "202 Accepted")
        self.assertEqual(result["plan"]["agent"]["id"], "openhands")
        self.assertEqual(result["approval"]["summary"], f"Execute task {result['task']['id']} with agent openhands")

    def test_dispatch_refuses_unconfigured_worker(self):
        self.registry.register_agent(
            "opencode", "OpenCode", "opencode", "http_server_adapter", ["coding"],
            owner_id="user:alice", state="configured", requires_approval=True,
        )
        status, result = self.request("POST", "/mausbot/dispatch", payload={
            "task": "Review code", "required_capabilities": ["coding"],
        })
        self.assertEqual(status, "409 Conflict")
        self.assertEqual(result["error"], "agent_worker_not_ready")

    def test_dispatch_routes_to_custom_mcp_agent_by_protocol(self):
        self.registry.register_agent(
            "mcp_research", "Research MCP", "mcp_stdio", "mcp-stdio",
            ["general", "research"], owner_id="user:alice",
            state="configured", requires_approval=True,
        )
        self.agent_registry.register(
            "mcp_research", "Research MCP", "Research agent", "mcp-stdio",
            owner_id="user:alice",
        )
        self.agent_registry.update_state("mcp_research", "configured", owner_id="user:alice")
        status, result = self.request("POST", "/mausbot/dispatch", payload={
            "task": "Research this topic",
            "required_capabilities": ["general"],
            "requested_agent": "mcp_research",
        })
        self.assertEqual(status, "202 Accepted")
        self.assertEqual(result["plan"]["agent"]["id"], "mcp_research")
        self.assertEqual(result["approval"]["summary"], f"Execute task {result['task']['id']} with agent mcp_research")

    def test_dispatch_refuses_unimplemented_agent_adapters(self):
        self.registry.register_agent(
            "cline", "Cline", "cline", "http", ["coding"],
            owner_id="user:alice", state="configured", requires_approval=True,
        )
        self.agent_registry.register(
            "cline", "Cline", "Coding agent", "http",
            owner_id="user:alice",
        )
        self.agent_registry.update_state("cline", "configured", owner_id="user:alice")
        status, result = self.request("POST", "/mausbot/dispatch", payload={
            "task": "Implement a feature", "required_capabilities": ["coding"],
            "requested_agent": "cline",
        })
        self.assertEqual(status, "501 Not Implemented")
        self.assertEqual(result["error"], "agent_dispatch_adapter_not_enabled")

    def test_chat_endpoint_routes_to_registered_local_model(self):
        class FakeModel:
            def complete(self, messages, **kwargs):
                return {"text": "Hello from the local model", "model": "test-model"}

        self.registry.register_model(
            "qwen-local", "vllm", "Qwen/Qwen3-8B", ["general"],
            owner_id="user:alice", endpoint="http://127.0.0.1:8000/v1",
        )
        self.app.coordinator.model_adapters["qwen-local"] = FakeModel()
        status, result = self.request("POST", "/mausbot/chat", payload={
            "messages": [{"role": "user", "content": "Hello"}],
            "required_capabilities": ["general"],
        })
        self.assertEqual(status, "200 OK")
        self.assertEqual(result["result"]["model_id"], "qwen-local")
        self.assertEqual(result["result"]["text"], "Hello from the local model")

    def test_chat_endpoint_rejects_non_boolean_remote_consent(self):
        status, result = self.request("POST", "/mausbot/chat", payload={
            "messages": [{"role": "user", "content": "Hello"}],
            "required_capabilities": ["general"], "allow_remote": "false",
        })
        self.assertEqual(status, "400 Bad Request")
        self.assertEqual(result["error"], "invalid_request")

    def test_unauthorized_and_oversized_requests_rejected(self):
        raw = b'{}'
        env = {"REQUEST_METHOD": "GET", "PATH_INFO": "/mausbot/agents",
               "HTTP_AUTHORIZATION": "Bearer invalid-token-0123456789abcdef", "CONTENT_LENGTH": "0",
               "wsgi.input": io.BytesIO(b"")}
        captured = {}
        def start(status, headers): captured["status"] = status
        b"".join(self.app(env, start))
        self.assertEqual(captured["status"], "401 Unauthorized")

        env["HTTP_AUTHORIZATION"] = "Bearer alice-token-0123456789abcdef0123456789"
        env["REQUEST_METHOD"] = "POST"
        env["PATH_INFO"] = "/mausbot/agents"
        env["CONTENT_LENGTH"] = "20000"
        env["wsgi.input"] = io.BytesIO(raw)
        b"".join(self.app(env, start))
        self.assertEqual(captured["status"], "413 Payload Too Large")

    def test_non_mausbot_paths_delegate_to_existing_workspace(self):
        status, body = self.request("GET", "/health")
        self.assertEqual(status, "200 OK")
        self.assertEqual(body, {"delegated": True})


if __name__ == "__main__":
    unittest.main()
