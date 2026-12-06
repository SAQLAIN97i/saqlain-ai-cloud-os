"""Telegram command handler that exposes MausBot to allowlisted owners."""
from __future__ import annotations

import re
from typing import Any


_APPROVAL_SUMMARY = re.compile(r"^Execute task ([A-Za-z0-9_-]{1,128}) with agent (opencode|hermes|aider)$")
_DISPATCH_AGENTS = {"opencode", "hermes", "aider"}
_MAX_TELEGRAM_TEXT = 3900


class MausBotTelegramHandler:
    """Handle a small, explicit Telegram command surface for MausBot."""

    def __init__(
        self, coordinator, registry, task_store, agent_registry,
        job_queue, approval_store, owner_by_telegram_user: dict[int, str],
    ):
        if not isinstance(owner_by_telegram_user, dict) or not owner_by_telegram_user:
            raise ValueError("At least one Telegram-user to owner mapping is required.")
        for user_id, owner_id in owner_by_telegram_user.items():
            if not isinstance(user_id, int) or isinstance(user_id, bool) or user_id <= 0:
                raise ValueError("Telegram user IDs must be positive integers.")
            if not isinstance(owner_id, str) or not owner_id.strip() or len(owner_id) > 120:
                raise ValueError("Mapped owner IDs must be non-empty strings of at most 120 characters.")
        self.coordinator = coordinator
        self.registry = registry
        self.task_store = task_store
        self.agent_registry = agent_registry
        self.job_queue = job_queue
        self.approval_store = approval_store
        self.owner_by_telegram_user = dict(owner_by_telegram_user)

    @staticmethod
    def _reply(chat_id: int, text: str) -> dict[str, Any]:
        text = text.strip() or "No response."
        if len(text) > _MAX_TELEGRAM_TEXT:
            text = text[:_MAX_TELEGRAM_TEXT - 20] + "\n[response truncated]"
        return {"chat_id": chat_id, "text": text}

    def _dispatch(self, owner_id: str, prompt: str, capabilities: list[str], requested_agent: str | None = None) -> str:
        if not prompt.strip() or len(prompt) > 4000:
            return "Task text must contain 1 to 4000 characters."
        try:
            plan = self.coordinator.plan(
                prompt, capabilities, owner_id=owner_id, requested_agent=requested_agent,
                data_classification="internal", risk="write",
            )
        except LookupError:
            return "No compatible MausBot agent is configured for this task."
        except ValueError as exc:
            return str(exc)
        agent_id = plan["agent"]["id"]
        if agent_id not in _DISPATCH_AGENTS:
            return f"{agent_id} is listed but does not yet have an executable worker adapter."
        agent = next((
            row for row in self.agent_registry.list_agents(owner_id=owner_id)
            if row.get("id") == agent_id
        ), None)
        if agent is None or agent.get("state") not in {"configured", "online"}:
            return f"{agent_id} is not ready. Its dedicated worker must be configured first."
        if not plan.get("approval_required"):
            return "This agent is missing its required approval policy; dispatch was refused."
        title = prompt.strip().splitlines()[0][:160]
        task = self.task_store.create_task(title, prompt.strip(), owner_id=owner_id)
        assigned = self.task_store.assign_agent(task["id"], agent_id, owner_id=owner_id)
        if assigned is None:
            self.task_store.update_status(task["id"], "failed", owner_id=owner_id)
            return "MausBot created the task but could not assign it. No job was queued."
        summary = f"Execute task {task['id']} with agent {agent_id}"
        approval = self.approval_store.create(
            "execute_task", summary, owner_id, owner_id=owner_id,
        )
        return (
            f"Task created: {task['id']}\nAgent: {agent_id}\n"
            f"Approval required: {approval['id']}\n"
            f"After reviewing the task, send /approve {approval['id']} then "
            f"/enqueue {task['id']} {approval['id']}."
        )

    def _approve(self, owner_id: str, approval_id: str) -> str:
        try:
            approval = self.approval_store.decide(
                approval_id, "approved", owner_id, owner_id=owner_id,
            )
        except ValueError as exc:
            return str(exc)
        if approval is None:
            return "Approval request was not found for your account."
        return f"Approved: {approval_id}. Use /enqueue <task_id> {approval_id} to queue the task."

    def _enqueue(self, owner_id: str, task_id: str, approval_id: str) -> str:
        approval = self.approval_store.get(approval_id, owner_id=owner_id)
        if not approval or approval.get("status") != "approved" or approval.get("action") != "execute_task":
            return "A matching approved task request is required before enqueue."
        match = _APPROVAL_SUMMARY.fullmatch(approval.get("summary", ""))
        if not match or match.group(1) != task_id:
            return "Approval does not match this task."
        agent_id = match.group(2)
        task = self.task_store.get_task(task_id, owner_id=owner_id)
        if not task or task.get("assigned_agent_id") != agent_id:
            return "Task not found or agent assignment does not match the approval."
        agent = next((
            row for row in self.agent_registry.list_agents(owner_id=owner_id)
            if row.get("id") == agent_id
        ), None)
        if agent is None or agent.get("state") not in {"configured", "online"}:
            return f"{agent_id} worker is not ready."
        existing = self.job_queue.list_jobs(status="queued", limit=500, owner_id=owner_id)
        existing += self.job_queue.list_jobs(status="running", limit=500, owner_id=owner_id)
        if any(job.get("task_id") == task_id or job.get("payload", {}).get("approval_id") == approval_id for job in existing):
            return f"Task {task_id} is already queued or running."
        payload = {
            "task_id": task_id, "approval_id": approval_id,
            "title": task.get("title", ""), "prompt": task.get("description", ""),
        }
        try:
            job = self.job_queue.enqueue(task_id, agent_id, payload, owner_id=owner_id)
        except ValueError as exc:
            return f"Could not enqueue task: {exc}"
        return f"Queued task {task_id} for {agent_id}. Job ID: {job['id']}."

    def _status(self, owner_id: str, task_id: str) -> str:
        task = self.task_store.get_task(task_id, owner_id=owner_id)
        if not task:
            return "Task not found."
        return (
            f"Task: {task['id']}\nTitle: {task.get('title', '')}\n"
            f"Status: {task.get('status', 'unknown')}\n"
            f"Agent: {task.get('assigned_agent_id') or 'unassigned'}"
        )

    def handle_update(self, update: dict[str, Any]):
        message = update.get("message") if isinstance(update, dict) else None
        if not isinstance(message, dict):
            return None
        sender, chat = message.get("from"), message.get("chat")
        if not isinstance(sender, dict) or not isinstance(chat, dict):
            return None
        user_id, chat_id = sender.get("id"), chat.get("id")
        if chat.get("type") != "private":
            return None
        if not isinstance(user_id, int) or isinstance(user_id, bool) or user_id <= 0 or not isinstance(chat_id, int) or isinstance(chat_id, bool) or chat_id <= 0:
            return None
        owner_id = self.owner_by_telegram_user.get(user_id)
        text = message.get("text")
        if owner_id is None or not isinstance(text, str) or not text.strip():
            return None

        raw = text.strip()
        command, _, argument = raw.partition(" ")
        command = command.split("@", 1)[0].lower()
        argument = argument.strip()
        if command in {"/start", "/help"}:
            reply = (
                "MausBot commands:\n"
                "/chat <text> — chat with a registered local model\n"
                "/task <text> — delegate a general task\n"
                "/code <text> — delegate a coding task to Aider\n"
                "/opencode <text> — delegate a coding task to OpenCode\n"
                "/agents — list configured agents\n"
                "/models — list registered models\n"
                "/approvals — list your pending approvals\n"
                "/approve <approval_id> — approve your pending task\n"
                "/reject <approval_id> — reject your pending task\n"
                "/enqueue <task_id> <approval_id> — queue an approved task\n"
                "/status <task_id> — check your task"
            )
        elif command == "/agents":
            rows = self.registry.list_agents(owner_id=owner_id)
            reply = "\n".join(
                f"{row['id']} — {row.get('state', 'planned')} — {', '.join(row.get('capabilities', []))}"
                for row in rows
            ) or "No agents are registered."
        elif command == "/models":
            rows = self.registry.list_models(owner_id=owner_id)
            reply = "\n".join(
                f"{row['id']} — {row.get('provider')} / {row.get('model_name')} — {row.get('data_policy')}"
                for row in rows
            ) or "No models are registered."
        elif command == "/chat":
            if not argument:
                reply = "Usage: /chat <your message>"
            else:
                try:
                    result = self.coordinator.complete_with_model(
                        [{"role": "user", "content": argument}],
                        ["general"], owner_id=owner_id, data_classification="internal",
                    )
                    reply = result["text"]
                except LookupError:
                    reply = "No compatible local chat model is configured."
                except (RuntimeError, ValueError) as exc:
                    reply = f"Model request failed: {exc}"
        elif command == "/task":
            reply = self._dispatch(owner_id, argument, ["general"])
        elif command == "/code":
            reply = self._dispatch(owner_id, argument, ["coding"], requested_agent="aider")
        elif command == "/opencode":
            reply = self._dispatch(owner_id, argument, ["coding"], requested_agent="opencode")
        elif command == "/approvals":
            rows = self.approval_store.list_pending(owner_id=owner_id)
            reply = "\\n".join(f"{row['id']} — {row.get('summary', '')}" for row in rows) or "No pending approvals."
        elif command == "/approve":
            reply = self._approve(owner_id, argument) if argument else "Usage: /approve <approval_id>"
        elif command == "/reject":
            try:
                decision = self.approval_store.decide(argument, "rejected", owner_id, owner_id=owner_id) if argument else None
                reply = f"Rejected: {argument}" if decision else "Usage: /reject <approval_id>"
            except ValueError as exc:
                reply = str(exc)
        elif command == "/enqueue":
            parts = argument.split()
            reply = self._enqueue(owner_id, parts[0], parts[1]) if len(parts) == 2 else "Usage: /enqueue <task_id> <approval_id>"
        elif command == "/status":
            reply = self._status(owner_id, argument) if argument else "Usage: /status <task_id>"
        else:
            reply = "Unknown command. Send /help to see available commands."
        return self._reply(chat_id, reply)
