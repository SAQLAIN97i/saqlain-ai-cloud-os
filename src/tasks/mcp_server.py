"""MCP server exposing narrowly scoped Saqlain workspace task operations.

Run from the repository root with: python -m src.tasks.mcp_server
The server uses stdio. Do not print to stdout; it is the MCP protocol stream.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from mcp.server import MCPServer
from mcp.types import ToolAnnotations

from src.tasks.store import TaskStore, VALID_STATUSES

server = MCPServer("saqlain-workspace-tasks")


def _store() -> TaskStore:
    path = os.environ.get("TASK_STORE_PATH", str(_REPO_ROOT / "data" / "tasks.json"))
    return TaskStore(path)


@server.tool(
    title="List workspace tasks",
    annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False),
)
def list_workspace_tasks() -> str:
    """List task records from the Saqlain AI Cloud OS workspace."""
    return json.dumps({"tasks": _store().list_tasks()}, ensure_ascii=False)


@server.tool(
    title="Get workspace task",
    annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False),
)
def get_workspace_task(task_id: str) -> str:
    """Retrieve one workspace task using its exact task ID."""
    task = _store().get_task(task_id)
    if task is None:
        return json.dumps({"error": "task_not_found"})
    return json.dumps({"task": task}, ensure_ascii=False)


@server.tool(
    title="Create workspace task",
    annotations=ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False),
)
def create_workspace_task(title: str, description: str = "") -> str:
    """Create a queued task record. This does not execute an agent or command."""
    task = _store().create_task(title, description)
    return json.dumps({"task": task}, ensure_ascii=False)


@server.tool(
    title="Update workspace task status",
    annotations=ToolAnnotations(destructive_hint=False, idempotent_hint=True, open_world_hint=False),
)
def update_workspace_task_status(task_id: str, status: str) -> str:
    """Update a task's lifecycle status; this does not start or stop execution."""
    if status not in VALID_STATUSES:
        return json.dumps({"error": "invalid_status", "allowed_statuses": sorted(VALID_STATUSES)})
    task = _store().update_status(task_id, status)
    if task is None:
        return json.dumps({"error": "task_not_found"})
    return json.dumps({"task": task}, ensure_ascii=False)


if __name__ == "__main__":
    server.run(transport="stdio")
