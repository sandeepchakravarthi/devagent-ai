"""Test-integrity guard.

Agents generate both code and tests, so an agent could "fix" a failure by
weakening a test. Once the Developer writes the tests they are locked by
content hash: the Debugging agent may not modify or delete them, and the
Tester refuses to run if a locked test changed.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field

from devagent.tools.reports import is_test_path


def content_hash(content: str) -> str:
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def lock_tests(files: dict[str, str], patterns: list[str]) -> dict[str, str]:
    return {p: content_hash(c) for p, c in files.items() if is_test_path(p, patterns)}


@dataclass
class ChangeResult:
    files: dict[str, str]
    applied: list[str] = field(default_factory=list)
    rejected: list[str] = field(default_factory=list)


def apply_changes(
    current: dict[str, str],
    changes: dict[str, str],
    deletions: list[str],
    *,
    locked: dict[str, str],
    patterns: list[str],
    allow_new_tests: bool,
) -> ChangeResult:
    """Apply model-proposed changes while protecting locked test files."""
    result = ChangeResult(files=dict(current))
    for path, content in changes.items():
        if path in locked:
            if content_hash(content) != locked[path]:
                result.rejected.append(path)
            continue
        if is_test_path(path, patterns) and not allow_new_tests:
            result.rejected.append(path)
            continue
        if result.files.get(path) != content:
            result.files[path] = content
            result.applied.append(path)
    for path in deletions:
        if path in locked or (is_test_path(path, patterns) and not allow_new_tests):
            result.rejected.append(path)
        elif path in result.files:
            del result.files[path]
            result.applied.append(path)
    return result


def verify_lock(files: dict[str, str], locked: dict[str, str]) -> list[str]:
    """Return locked test files that are missing or were modified."""
    violations = []
    for path, digest in locked.items():
        if path not in files:
            violations.append(f"{path} (deleted)")
        elif content_hash(files[path]) != digest:
            violations.append(f"{path} (modified)")
    return violations
