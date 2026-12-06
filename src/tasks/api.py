"""Authenticated WSGI API for task metadata; no task execution is performed."""
from __future__ import annotations

import hmac
import json
import re
from typing import Callable, Iterable
from wsgiref.util import setup_testing_defaults

from .store import TaskStore

MAX_BODY_BYTES = 16_384
TASK_ID_RE = re.compile(r"^[0-9a-f-]{36}$")


def create_app(store: TaskStore, api_token: str) -> Callable:
    """Return a dependency-free WSGI application protected by a bearer token."""
    if not api_token:
        raise ValueError("An API token is required.")

    def respond(start_response, status: str, payload: dict):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        start_response(status, [
            ("Content-Type", "application/json; charset=utf-8"),
            ("Content-Length", str(len(body))),
            ("Cache-Control", "no-store"),
        ])
        return [body]

    def app(environ, start_response):
        method = environ.get("REQUEST_METHOD", "GET").upper()
        path = environ.get("PATH_INFO", "/")
        supplied = environ.get("HTTP_AUTHORIZATION", "")
        expected = "Bearer " + api_token
        if not hmac.compare_digest(supplied, expected):
            return respond(start_response, "401 Unauthorized", {"ok": False, "error": "unauthorized"})

        if method == "GET" and path == "/health":
            return respond(start_response, "200 OK", {"ok": True, "service": "tasks"})

        if method == "GET" and path == "/tasks":
            try:
                return respond(start_response, "200 OK", {"ok": True, "tasks": store.list_tasks()})
            except RuntimeError:
                return respond(start_response, "500 Internal Server Error", {"ok": False, "error": "task_store_unavailable"})

        if method == "POST" and path == "/tasks":
            try:
                length = int(environ.get("CONTENT_LENGTH") or "0")
            except ValueError:
                return respond(start_response, "400 Bad Request", {"ok": False, "error": "invalid_content_length"})
            if length < 0 or length > MAX_BODY_BYTES:
                return respond(start_response, "413 Payload Too Large", {"ok": False, "error": "body_too_large"})
            try:
                raw = environ["wsgi.input"].read(length)
                payload = json.loads(raw.decode("utf-8"))
            except (KeyError, UnicodeDecodeError, json.JSONDecodeError):
                return respond(start_response, "400 Bad Request", {"ok": False, "error": "invalid_json"})
            if not isinstance(payload, dict):
                return respond(start_response, "400 Bad Request", {"ok": False, "error": "invalid_payload"})
            try:
                task = store.create_task(payload.get("title"), payload.get("description", ""))
            except ValueError as exc:
                return respond(start_response, "400 Bad Request", {"ok": False, "error": str(exc)})
            except RuntimeError:
                return respond(start_response, "500 Internal Server Error", {"ok": False, "error": "task_store_unavailable"})
            return respond(start_response, "201 Created", {"ok": True, "task": task})

        match = re.fullmatch(r"/tasks/([^/]+)(?:/status)?", path)
        if match:
            task_id = match.group(1)
            if not TASK_ID_RE.fullmatch(task_id):
                return respond(start_response, "404 Not Found", {"ok": False, "error": "not_found"})
            if method == "GET" and not path.endswith("/status"):
                try:
                    task = store.get_task(task_id)
                except RuntimeError:
                    return respond(start_response, "500 Internal Server Error", {"ok": False, "error": "task_store_unavailable"})
                if task is None:
                    return respond(start_response, "404 Not Found", {"ok": False, "error": "not_found"})
                return respond(start_response, "200 OK", {"ok": True, "task": task})

            if method == "PATCH" and path.endswith("/status"):
                try:
                    length = int(environ.get("CONTENT_LENGTH") or "0")
                    if length < 0 or length > MAX_BODY_BYTES:
                        return respond(start_response, "413 Payload Too Large", {"ok": False, "error": "body_too_large"})
                    payload = json.loads(environ["wsgi.input"].read(length).decode("utf-8"))
                except (ValueError, KeyError, UnicodeDecodeError, json.JSONDecodeError):
                    return respond(start_response, "400 Bad Request", {"ok": False, "error": "invalid_json"})
                if not isinstance(payload, dict):
                    return respond(start_response, "400 Bad Request", {"ok": False, "error": "invalid_payload"})
                try:
                    task = store.update_status(task_id, payload.get("status"))
                except ValueError as exc:
                    return respond(start_response, "400 Bad Request", {"ok": False, "error": str(exc)})
                except RuntimeError:
                    return respond(start_response, "500 Internal Server Error", {"ok": False, "error": "task_store_unavailable"})
                if task is None:
                    return respond(start_response, "404 Not Found", {"ok": False, "error": "not_found"})
                return respond(start_response, "200 OK", {"ok": True, "task": task})

        return respond(start_response, "404 Not Found", {"ok": False, "error": "not_found"})

    return app
