"""Read-only project inspection and reviewable code-change proposals.

This module never executes code or writes project files. A trusted host may
supply a workspace root; edits are returned as diffs for a separate approval
and application workflow.
"""
from __future__ import annotations

import difflib
from pathlib import Path
from typing import Protocol

MAX_SOURCE_BYTES = 256_000
MAX_PROPOSAL_BYTES = 256_000
MAX_DIFF_BYTES = 512_000
ALLOWED_SUFFIXES = {".py", ".js", ".jsx", ".ts", ".tsx", ".json", ".yml", ".yaml", ".toml", ".md", ".html", ".css", ".sh"}
BLOCKED_PARTS = {".git", ".venv", "venv", "__pycache__", "node_modules", ".env", "secrets", "data"}


def _safe_relative_path(value: str) -> Path:
    if not isinstance(value, str) or not value or len(value) > 500:
        raise ValueError("A project-relative file path is required.")
    path = Path(value)
    if path.is_absolute() or any(part in {"", ".", ".."} for part in path.parts):
        raise ValueError("Only normalized project-relative paths are allowed.")
    if any(part.lower() in BLOCKED_PARTS or part.lower().startswith(".env") for part in path.parts):
        raise ValueError("This project path is restricted.")
    if path.suffix.lower() not in ALLOWED_SUFFIXES:
        raise ValueError("This file type is not enabled for code-agent access.")
    return path


class CodingWorkspace:
    def __init__(self, root: str | Path):
        self.root = Path(root).expanduser().resolve()
        if not self.root.exists() or not self.root.is_dir():
            raise ValueError("Coding workspace root must be an existing directory.")

    def _resolve(self, relative_path: str) -> Path:
        relative = _safe_relative_path(relative_path)
        target = self.root / relative
        # Reject symlinks in every path component, including the final file.
        current = self.root
        for part in relative.parts:
            current = current / part
            if current.is_symlink():
                raise ValueError("Symlinks are not allowed in coding workspace paths.")
        resolved = target.resolve(strict=False)
        if not resolved.is_relative_to(self.root):
            raise ValueError("Project path escapes the configured workspace.")
        return resolved

    def inspect_file(self, relative_path: str) -> dict[str, str | int]:
        target = self._resolve(relative_path)
        if not target.exists() or not target.is_file():
            raise FileNotFoundError("Project file was not found.")
        if target.stat().st_size > MAX_SOURCE_BYTES:
            raise ValueError("Project file exceeds the inspection size limit.")
        content = target.read_text(encoding="utf-8")
        return {"path": relative_path, "content": content, "size_bytes": len(content.encode("utf-8"))}

    def propose_edit(self, relative_path: str, new_content: str) -> dict[str, str | int]:
        if not isinstance(new_content, str):
            raise ValueError("Proposed content must be text.")
        encoded = new_content.encode("utf-8")
        if len(encoded) > MAX_PROPOSAL_BYTES:
            raise ValueError("Proposed content exceeds the size limit.")
        current = self.inspect_file(relative_path)
        old_lines = str(current["content"]).splitlines(keepends=True)
        new_lines = new_content.splitlines(keepends=True)
        diff = "".join(difflib.unified_diff(
            old_lines, new_lines,
            fromfile=f"a/{relative_path}", tofile=f"b/{relative_path}"
        ))
        if len(diff.encode("utf-8")) > MAX_DIFF_BYTES:
            raise ValueError("Generated diff exceeds the size limit.")
        return {"path": relative_path, "diff": diff, "status": "review_required",
                "changed": old_lines != new_lines}


class CodingAgentAdapter(Protocol):
    def propose(self, instruction: str, workspace: CodingWorkspace) -> dict[str, str]:
        """Return a proposed path and replacement text; must not apply changes."""
        ...
