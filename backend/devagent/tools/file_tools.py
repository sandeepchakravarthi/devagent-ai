"""Path-safe file operations scoped to one task workspace.

Every path the model produces is untrusted. Paths are normalised to POSIX,
must be relative, may not contain ``..``, may not point into ``.git`` and
must have an allowed extension. Writes never follow symlinks.
"""

from __future__ import annotations

import os
import re
import shutil
from pathlib import Path, PurePosixPath

from devagent.core.config import Settings
from devagent.core.exceptions import UnsafePathError

_TASK_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_FORBIDDEN_PARTS = {".git", ".github", ".devagent", "__pycache__"}


def normalize_relative_path(path: str) -> str:
    """Validate an untrusted relative path and return it in POSIX form."""
    if not isinstance(path, str) or not path.strip():
        raise UnsafePathError("Empty file path")
    if "\x00" in path:
        raise UnsafePathError(f"Null byte in path: {path!r}")
    cleaned = path.strip().replace("\\", "/")
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    if cleaned.startswith("/") or re.match(r"^[A-Za-z]:", cleaned):
        raise UnsafePathError(f"Absolute paths are not allowed: {path}")
    parts = PurePosixPath(cleaned).parts
    if not parts or any(part in {"..", ""} for part in parts):
        raise UnsafePathError(f"Path traversal is not allowed: {path}")
    if any(part in _FORBIDDEN_PARTS for part in parts):
        raise UnsafePathError(f"Writing to '{path}' is not allowed")
    return str(PurePosixPath(*parts))


def validate_generated_files(
    settings: Settings, files: dict[str, str]
) -> tuple[dict[str, str], list[str]]:
    """Return ``(valid_files, errors)`` for a set of model-generated files."""
    cfg = settings.workflow
    allowed_ext = {ext.lower() for ext in cfg.allowed_file_extensions}
    valid: dict[str, str] = {}
    errors: list[str] = []
    for raw_path, content in files.items():
        try:
            path = normalize_relative_path(raw_path)
        except UnsafePathError as exc:
            errors.append(str(exc))
            continue
        suffix = PurePosixPath(path).suffix.lower()
        if suffix not in allowed_ext:
            errors.append(f"File type '{suffix or '(none)'}' is not allowed: {path}")
            continue
        if len(content.encode("utf-8")) > cfg.max_file_bytes:
            errors.append(f"File is larger than {cfg.max_file_bytes} bytes: {path}")
            continue
        valid[path] = content
    if len(valid) > cfg.max_files_per_task:
        errors.append(f"Too many files ({len(valid)} > {cfg.max_files_per_task})")
        valid = dict(list(valid.items())[: cfg.max_files_per_task])
    return valid, errors


class WorkspaceFS:
    """Filesystem view of ``<workspace_root>/<task_id>``."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._root = settings.workspace_root

    def task_dir(self, task_id: str) -> Path:
        if not _TASK_ID_RE.match(task_id):
            raise UnsafePathError(f"Invalid task id: {task_id!r}")
        return self._root / task_id

    def _resolve(self, task_id: str, path: str) -> Path:
        base = self.task_dir(task_id).resolve()
        target = (base / normalize_relative_path(path)).resolve()
        if base != target and base not in target.parents:
            raise UnsafePathError(f"Path escapes the workspace: {path}")
        return target

    def write_files(
        self, task_id: str, files: dict[str, str], *, replace: bool = True
    ) -> list[str]:
        valid, errors = validate_generated_files(self._settings, files)
        if errors:
            raise UnsafePathError("; ".join(errors))
        base = self.task_dir(task_id)
        if replace and base.exists():
            shutil.rmtree(base)
        base.mkdir(parents=True, exist_ok=True)
        written: list[str] = []
        for path, content in sorted(valid.items()):
            target = self._resolve(task_id, path)
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.is_symlink():
                raise UnsafePathError(f"Refusing to write through a symlink: {path}")
            flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
            fd = os.open(target, flags, 0o644)
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(content)
            written.append(path)
        return written

    def read_file(self, task_id: str, path: str) -> str:
        target = self._resolve(task_id, path)
        if not target.is_file() or target.is_symlink():
            raise FileNotFoundError(path)
        return target.read_text(encoding="utf-8")

    def list_files(self, task_id: str) -> list[str]:
        base = self.task_dir(task_id)
        if not base.exists():
            return []
        result = []
        for item in sorted(base.rglob("*")):
            if item.is_file() and not item.is_symlink():
                result.append(item.relative_to(base).as_posix())
        return result

    def snapshot(self, task_id: str) -> dict[str, str]:
        return {path: self.read_file(task_id, path) for path in self.list_files(task_id)}
