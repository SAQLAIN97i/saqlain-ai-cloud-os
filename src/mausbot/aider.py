"""Aider CLI adapter for trusted local OpenAI-compatible model servers."""
from __future__ import annotations

import os
import shutil
import signal
import subprocess
import tempfile
import threading
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit


class AiderCLIAdapter:
    """Run Aider in one-shot message-file mode without shell or auto-commits."""

    def __init__(
        self, workspace_dir: str | Path, model: str, base_url: str, *,
        executable: str = "aider", api_key: str | None = None,
        timeout_seconds: int = 1800, max_output_bytes: int = 8_000_000,
    ):
        workspace = Path(workspace_dir).expanduser()
        if not workspace.is_absolute():
            raise ValueError("workspace_dir must be an absolute path.")
        try:
            workspace = workspace.resolve(strict=True)
        except OSError as exc:
            raise ValueError("workspace_dir must be an existing directory.") from exc
        if not workspace.is_dir():
            raise ValueError("workspace_dir must be an existing directory.")
        resolved = shutil.which(executable) if not Path(executable).is_absolute() else executable
        if not resolved:
            raise ValueError("Aider executable was not found.")
        executable_path = Path(resolved).resolve()
        if not executable_path.is_file() or not os.access(executable_path, os.X_OK):
            raise ValueError("Aider executable must be an executable file.")
        parsed = urlsplit(base_url)
        if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost", "::1", "llama"} or parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError("Aider model endpoint must use loopback HTTP or the trusted in-network llama service.")
        if not isinstance(model, str) or not model.strip() or len(model) > 200:
            raise ValueError("model must be a non-empty string of at most 200 characters.")
        if api_key is not None and (not isinstance(api_key, str) or not api_key or len(api_key) > 1024 or any(ord(ch) < 32 for ch in api_key)):
            raise ValueError("api_key must be a non-empty secret of at most 1024 characters.")
        if not isinstance(timeout_seconds, int) or isinstance(timeout_seconds, bool) or not 1 <= timeout_seconds <= 3600:
            raise ValueError("timeout_seconds must be between 1 and 3600.")
        if not isinstance(max_output_bytes, int) or isinstance(max_output_bytes, bool) or not 1024 <= max_output_bytes <= 32_000_000:
            raise ValueError("max_output_bytes must be between 1024 and 32000000.")
        self.workspace_dir = workspace
        self.executable = str(executable_path)
        self.model = model.strip()
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key or "local"
        self.timeout_seconds = timeout_seconds
        self.max_output_bytes = max_output_bytes

    def _command(self, message_file: str) -> list[str]:
        return [
            self.executable, "--model", f"openai/{self.model}",
            "--openai-api-base", self.base_url,
            "--message-file", message_file,
            "--no-auto-commits", "--no-stream", "--no-pretty",
            "--no-check-update", "--analytics-disable",
            "--config", os.devnull, "--env-file", os.devnull,
            "--no-fancy-input", "--no-multiline", "--no-restore-chat-history",
            "--no-auto-lint", "--no-auto-test", "--subtree-only",
            "--chat-history-file", os.devnull,
            "--input-history-file", os.devnull,
            "--llm-history-file", os.devnull,
        ]

    def execute(self, payload: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(payload, dict) or not isinstance(context, dict):
            raise ValueError("payload and context must be objects.")
        prompt = payload.get("prompt") or payload.get("task") or payload.get("description") or payload.get("title")
        if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 60_000:
            raise ValueError("A prompt of 1 to 60000 characters is required.")
        fd, message_path = tempfile.mkstemp(prefix="mausbot-aider-", suffix=".txt")
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(prompt.strip())
            env = {
                key: os.environ[key] for key in ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR")
                if key in os.environ
            }
            env.setdefault("PATH", str(Path(self.executable).parent) + os.pathsep + os.defpath)
            env["HOME"] = str(Path(tempfile.gettempdir()) / "mausbot-aider-home")
            Path(env["HOME"]).mkdir(mode=0o700, parents=True, exist_ok=True)
            env.setdefault("LANG", "C.UTF-8")
            env["AIDER_OPENAI_API_KEY"] = self.api_key
            process = subprocess.Popen(
                self._command(message_path), cwd=str(self.workspace_dir), env=env,
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                shell=False, start_new_session=(os.name == "posix"),
            )
            stdout = bytearray()
            stderr = bytearray()
            overflow = threading.Event()

            def kill_group():
                try:
                    if os.name == "posix":
                        os.killpg(process.pid, signal.SIGKILL)
                    else:
                        process.kill()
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
                        kill_group()

            out_thread = threading.Thread(target=drain, args=(process.stdout, stdout), daemon=True)
            err_thread = threading.Thread(target=drain, args=(process.stderr, stderr), daemon=True)
            out_thread.start()
            err_thread.start()
            try:
                return_code = process.wait(timeout=self.timeout_seconds)
            except subprocess.TimeoutExpired:
                kill_group()
                process.wait()
                raise RuntimeError("Aider task exceeded the configured timeout.") from None
            finally:
                out_thread.join(timeout=5)
                err_thread.join(timeout=5)
            if overflow.is_set():
                raise RuntimeError("Aider output exceeded the configured size limit.")
            if return_code != 0:
                raise RuntimeError(f"Aider CLI exited with status {return_code}.")
            output = stdout.decode("utf-8", errors="replace").strip()
            if not output:
                raise RuntimeError("Aider returned no assistant output.")
            return {"provider": "aider", "model": self.model, "text": output}
        finally:
            try:
                os.unlink(message_path)
            except FileNotFoundError:
                pass
