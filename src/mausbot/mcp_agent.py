"""MCP stdio tool adapter for third-party agent runtimes."""
from __future__ import annotations

import json
import os
import queue
import re
import shutil
import signal
import subprocess
import threading
import time
from pathlib import Path
from typing import Any


class MCPToolAgentAdapter:
    """Launch a trusted MCP stdio server and call one configured task tool."""

    def __init__(
        self, command: str, args: list[str], tool_name: str, *,
        prompt_argument: str = "prompt", static_arguments: dict[str, Any] | None = None,
        server_env: dict[str, str] | None = None,
        timeout_seconds: int = 1800, max_output_bytes: int = 8_000_000,
        max_protocol_line_bytes: int = 1_000_000,
        protocol_version: str = "2025-06-18",
    ):
        resolved = shutil.which(command) if not Path(command).is_absolute() else command
        if not resolved:
            raise ValueError("MCP server command was not found.")
        executable = Path(resolved).resolve()
        if not executable.is_file() or not os.access(executable, os.X_OK):
            raise ValueError("MCP server command must be an executable file.")
        if not isinstance(args, list) or len(args) > 64 or any(not isinstance(arg, str) or len(arg) > 2048 or "\x00" in arg for arg in args):
            raise ValueError("MCP server args must be a list of at most 64 safe strings.")
        if not isinstance(tool_name, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", tool_name):
            raise ValueError("tool_name is invalid.")
        if not isinstance(prompt_argument, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", prompt_argument):
            raise ValueError("prompt_argument is invalid.")
        if static_arguments is None:
            static_arguments = {}
        if not isinstance(static_arguments, dict) or len(json.dumps(static_arguments, ensure_ascii=False).encode("utf-8")) > 32_000:
            raise ValueError("static_arguments must be a JSON object of at most 32 KB.")
        if server_env is None:
            server_env = {}
        if not isinstance(server_env, dict) or len(server_env) > 64:
            raise ValueError("server_env must be an object with at most 64 entries.")
        for key, value in server_env.items():
            if not isinstance(key, str) or not re.fullmatch(r"[A-Z_][A-Z0-9_]{0,63}", key):
                raise ValueError("MCP server environment keys must be uppercase identifiers.")
            if not isinstance(value, str) or len(value) > 8192 or "\x00" in value:
                raise ValueError("MCP server environment values must be safe strings.")
        if not isinstance(timeout_seconds, int) or isinstance(timeout_seconds, bool) or not 1 <= timeout_seconds <= 3600:
            raise ValueError("timeout_seconds must be between 1 and 3600.")
        if not isinstance(max_output_bytes, int) or isinstance(max_output_bytes, bool) or not 1024 <= max_output_bytes <= 32_000_000:
            raise ValueError("max_output_bytes must be between 1024 and 32000000.")
        if not isinstance(max_protocol_line_bytes, int) or isinstance(max_protocol_line_bytes, bool) or not 1024 <= max_protocol_line_bytes <= 4_000_000:
            raise ValueError("max_protocol_line_bytes must be between 1024 and 4000000.")
        if protocol_version not in {"2025-06-18", "2025-03-26", "2024-11-05"}:
            raise ValueError("Unsupported MCP protocol version.")
        self.command = str(executable)
        self.args = list(args)
        self.tool_name = tool_name
        self.prompt_argument = prompt_argument
        self.static_arguments = dict(static_arguments)
        self.server_env = dict(server_env)
        self.timeout_seconds = timeout_seconds
        self.max_output_bytes = max_output_bytes
        self.max_protocol_line_bytes = max_protocol_line_bytes
        self.protocol_version = protocol_version

    def _run(self, arguments: dict[str, Any]) -> str:
        env = {
            key: os.environ[key] for key in ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR")
            if key in os.environ
        }
        env.setdefault("PATH", str(Path(self.command).parent) + os.pathsep + os.defpath)
        env.setdefault("HOME", str(Path.home()))
        env.setdefault("LANG", "C.UTF-8")
        env.update(self.server_env)
        process = subprocess.Popen(
            [self.command, *self.args], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, env=env, shell=False, start_new_session=(os.name == "posix"),
        )
        lines: queue.Queue[bytes | None | Exception] = queue.Queue(maxsize=128)
        stderr_bytes = bytearray()

        def read_stdout():
            try:
                while True:
                    line = process.stdout.readline(self.max_protocol_line_bytes + 1)
                    if not line:
                        lines.put(None)
                        return
                    if len(line) > self.max_protocol_line_bytes:
                        lines.put(RuntimeError("MCP server protocol line exceeded the size limit."))
                        return
                    lines.put(line)
            except Exception as exc:
                lines.put(exc)

        def drain_stderr():
            while True:
                chunk = process.stderr.read(8192)
                if not chunk:
                    return
                if len(stderr_bytes) < self.max_output_bytes:
                    stderr_bytes.extend(chunk[: self.max_output_bytes - len(stderr_bytes)])

        stdout_thread = threading.Thread(target=read_stdout, daemon=True)
        stderr_thread = threading.Thread(target=drain_stderr, daemon=True)
        stdout_thread.start()
        stderr_thread.start()
        deadline = time.monotonic() + self.timeout_seconds
        next_id = 0

        def send(message: dict[str, Any]):
            encoded = json.dumps(message, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n"
            if len(encoded) > self.max_protocol_line_bytes:
                raise ValueError("MCP request exceeded the protocol line size limit.")
            process.stdin.write(encoded)
            process.stdin.flush()

        def request(method: str, params: dict[str, Any]):
            nonlocal next_id
            next_id += 1
            request_id = next_id
            send({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("MCP server request timed out.")
                try:
                    line = lines.get(timeout=remaining)
                except queue.Empty:
                    raise TimeoutError("MCP server request timed out.") from None
                if line is None:
                    raise RuntimeError("MCP server closed its stdout stream.")
                if isinstance(line, Exception):
                    raise line
                try:
                    message = json.loads(line.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    raise RuntimeError("MCP server emitted invalid JSON-RPC.") from None
                if not isinstance(message, dict):
                    continue
                if message.get("id") != request_id:
                    continue
                if "error" in message:
                    error = message.get("error") or {}
                    raise RuntimeError(f"MCP {method} failed: {str(error.get('message', 'server error'))[:500]}")
                return message.get("result")

        try:
            init = request("initialize", {
                "protocolVersion": self.protocol_version,
                "capabilities": {},
                "clientInfo": {"name": "mausbot-agent-adapter", "version": "1.0.0"},
            })
            if not isinstance(init, dict) or not isinstance(init.get("protocolVersion"), str):
                raise RuntimeError("MCP server returned an invalid initialize response.")
            send({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}})
            listed = request("tools/list", {})
            tools = listed.get("tools", []) if isinstance(listed, dict) else []
            tool = next((item for item in tools if isinstance(item, dict) and item.get("name") == self.tool_name), None)
            if tool is None:
                raise RuntimeError("Configured MCP task tool was not found.")
            schema = tool.get("inputSchema", {})
            properties = schema.get("properties", {}) if isinstance(schema, dict) else {}
            if isinstance(properties, dict) and properties and self.prompt_argument not in properties:
                raise RuntimeError("Configured prompt argument is not present in the MCP tool schema.")
            result = request("tools/call", {"name": self.tool_name, "arguments": arguments})
            if not isinstance(result, dict):
                raise RuntimeError("MCP tool returned an invalid result.")
            if result.get("isError") is True:
                raise RuntimeError("MCP task tool reported an execution error.")
            structured = result.get("structuredContent")
            if structured is not None:
                output = json.dumps(structured, ensure_ascii=False)
            else:
                blocks = result.get("content", [])
                output = "\n".join(
                    item.get("text", "") for item in blocks
                    if isinstance(item, dict) and item.get("type") == "text"
                )
            if not output.strip():
                raise RuntimeError("MCP task tool returned no text output.")
            if len(output.encode("utf-8")) > self.max_output_bytes:
                raise RuntimeError("MCP tool output exceeded the configured size limit.")
            return output.strip()
        finally:
            try:
                process.stdin.close()
            except OSError:
                pass
            try:
                if os.name == "posix":
                    os.killpg(process.pid, signal.SIGTERM)
                else:
                    process.terminate()
            except (ProcessLookupError, OSError):
                pass
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                try:
                    if os.name == "posix":
                        os.killpg(process.pid, signal.SIGKILL)
                    else:
                        process.kill()
                except (ProcessLookupError, OSError):
                    pass
                process.wait()
            stdout_thread.join(timeout=2)
            stderr_thread.join(timeout=2)
            for stream in (process.stdout, process.stderr):
                try:
                    stream.close()
                except OSError:
                    pass

    def execute(self, payload: dict[str, Any], context: dict[str, Any] | None = None) -> dict[str, Any]:
        if not isinstance(payload, dict) or (context is not None and not isinstance(context, dict)):
            raise ValueError("payload and context must be objects.")
        prompt = payload.get("prompt") or payload.get("task") or payload.get("description") or payload.get("title")
        if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 60_000:
            raise ValueError("A prompt of 1 to 60000 characters is required.")
        arguments = dict(self.static_arguments)
        arguments[self.prompt_argument] = prompt.strip()
        output = self._run(arguments)
        return {"provider": "mcp-stdio", "tool_name": self.tool_name, "text": output}
