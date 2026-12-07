"""Hermes Agent CLI adapter for a trusted local worker."""
from __future__ import annotations

import os
import re
import shutil
import signal
import subprocess
import threading
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit


_ENV_NAME = re.compile(r"^[A-Z_][A-Z0-9_]{0,63}$")
_TOOLSET = re.compile(r"^[a-z][a-z0-9_-]{0,39}$")
_DEFAULT_ENV = (
    "PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "HERMES_HOME",
)


class HermesCLIAdapter:
    """Run Hermes in non-interactive one-shot mode without shell invocation."""

    def __init__(
        self, workspace_dir: str | Path, model: str, *,
        executable: str = "hermes", provider: str = "lmstudio",
        base_url: str | None = None, api_key: str | None = None,
        toolsets: list[str] | None = None,
        max_turns: int = 40, timeout_seconds: int = 1800,
        max_output_bytes: int = 8_000_000,
        env_allowlist: tuple[str, ...] | list[str] | None = None,
        checkpoints: bool = True,
    ):
        directory = Path(workspace_dir).expanduser()
        if not directory.is_absolute():
            raise ValueError("workspace_dir must be an absolute path.")
        try:
            directory = directory.resolve(strict=True)
        except OSError as exc:
            raise ValueError("workspace_dir must be an existing directory.") from exc
        if not directory.is_dir():
            raise ValueError("workspace_dir must be an existing directory.")
        resolved = shutil.which(executable) if not Path(executable).is_absolute() else executable
        if not resolved:
            raise ValueError("Hermes executable was not found.")
        executable_path = Path(resolved).resolve()
        if not executable_path.is_file() or not os.access(executable_path, os.X_OK):
            raise ValueError("Hermes executable must be an executable file.")
        if not isinstance(model, str) or not model.strip() or len(model) > 200:
            raise ValueError("model must be a non-empty string of at most 200 characters.")
        if provider not in {"lmstudio", "custom"}:
            raise ValueError("Only local Hermes providers lmstudio and custom are enabled by default.")
        if api_key is not None and (not isinstance(api_key, str) or not api_key or len(api_key) > 1024 or any(ord(ch) < 32 for ch in api_key)):
            raise ValueError("api_key must be a non-empty secret of at most 1024 characters.")
        if provider == "custom":
            parsed = urlsplit(base_url or "")
            if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost", "::1", "llama", "localai"} or parsed.username or parsed.password or parsed.query or parsed.fragment:
                raise ValueError("Hermes custom provider must use loopback HTTP or the trusted in-network llama or LocalAI service.")
        elif base_url is not None:
            raise ValueError("base_url is only valid with the custom provider.")
        if not isinstance(max_turns, int) or isinstance(max_turns, bool) or not 1 <= max_turns <= 200:
            raise ValueError("max_turns must be between 1 and 200.")
        if not isinstance(timeout_seconds, int) or isinstance(timeout_seconds, bool) or not 1 <= timeout_seconds <= 3600:
            raise ValueError("timeout_seconds must be between 1 and 3600.")
        if not isinstance(max_output_bytes, int) or isinstance(max_output_bytes, bool) or not 1024 <= max_output_bytes <= 32_000_000:
            raise ValueError("max_output_bytes must be between 1024 and 32000000.")
        if not isinstance(checkpoints, bool):
            raise ValueError("checkpoints must be a boolean.")
        toolsets = list(toolsets or [])
        if any(not isinstance(item, str) or not _TOOLSET.fullmatch(item) for item in toolsets):
            raise ValueError("toolsets must be lowercase identifiers.")
        allowed_env = tuple(env_allowlist or _DEFAULT_ENV)
        if any(not isinstance(key, str) or not _ENV_NAME.fullmatch(key) for key in allowed_env):
            raise ValueError("env_allowlist contains an invalid variable name.")
        self.workspace_dir = directory
        self.executable = str(executable_path)
        self.model = model.strip()
        self.provider = provider
        self.base_url = base_url
        self.api_key = api_key
        self.toolsets = toolsets
        self.max_turns = max_turns
        self.timeout_seconds = timeout_seconds
        self.max_output_bytes = max_output_bytes
        self.env_allowlist = allowed_env
        self.checkpoints = checkpoints

    def _environment(self) -> dict[str, str]:
        env = {key: os.environ[key] for key in self.env_allowlist if key in os.environ}
        env.setdefault("PATH", str(Path(self.executable).parent) + os.pathsep + os.defpath)
        env.setdefault("HOME", str(Path.home()))
        env.setdefault("LANG", "C.UTF-8")
        if self.api_key:
            env["OPENAI_API_KEY"] = self.api_key
        return env

    def _command(self) -> list[str]:
        command = [
            self.executable, "chat", "--oneshot", "--quiet",
            "--query-file", "-", "--provider", self.provider,
            "--model", self.model, "--max-turns", str(self.max_turns),
            "--source", "tool",
        ]
        if self.provider == "custom":
            command.extend(["--base-url", self.base_url])
        if self.toolsets:
            command.extend(["--toolsets", ",".join(self.toolsets)])
        if self.checkpoints:
            command.append("--checkpoints")
        return command

    def execute(self, payload: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(payload, dict) or not isinstance(context, dict):
            raise ValueError("payload and context must be objects.")
        prompt = payload.get("prompt")
        if prompt is None:
            prompt = payload.get("task") or payload.get("description") or payload.get("title")
        if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 60_000:
            raise ValueError("A prompt of 1 to 60000 characters is required.")

        process = subprocess.Popen(
            self._command(), cwd=str(self.workspace_dir), env=self._environment(),
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            shell=False, start_new_session=(os.name == "posix"),
        )
        stdout = bytearray()
        stderr = bytearray()
        overflow = threading.Event()

        def terminate_process():
            try:
                if os.name == "posix":
                    os.killpg(process.pid, signal.SIGKILL)
                else:
                    process.terminate()
            except (ProcessLookupError, OSError):
                pass

        def drain(stream, sink):
            while True:
                chunk = stream.read(8192)
                if not chunk:
                    return
                remaining = self.max_output_bytes - len(sink)
                if remaining > 0:
                    sink.extend(chunk[:remaining])
                if len(chunk) > remaining:
                    overflow.set()
                    terminate_process()

        out_thread = threading.Thread(target=drain, args=(process.stdout, stdout), daemon=True)
        err_thread = threading.Thread(target=drain, args=(process.stderr, stderr), daemon=True)
        out_thread.start()
        err_thread.start()
        try:
            process.stdin.write(prompt.strip().encode("utf-8"))
            process.stdin.close()
            return_code = process.wait(timeout=self.timeout_seconds)
        except subprocess.TimeoutExpired:
            if os.name == "posix":
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            else:
                process.kill()
            process.wait()
            raise RuntimeError("Hermes task exceeded the configured timeout.") from None
        except (BrokenPipeError, OSError):
            terminate_process()
            process.wait()
            raise RuntimeError("Hermes closed its input stream unexpectedly.") from None
        finally:
            try:
                process.stdin.close()
            except OSError:
                pass
            out_thread.join(timeout=5)
            err_thread.join(timeout=5)
        if overflow.is_set():
            raise RuntimeError("Hermes output exceeded the configured size limit.")
        if return_code != 0:
            raise RuntimeError(f"Hermes CLI exited with status {return_code}.")
        text = stdout.decode("utf-8", errors="replace").strip()
        if not text:
            raise RuntimeError("Hermes returned no assistant text.")
        return {
            "provider": "hermes", "model": self.model,
            "text": text, "workspace": str(self.workspace_dir),
        }
