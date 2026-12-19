from __future__ import annotations

import os

import pytest
from devagent.core.exceptions import UnsafePathError
from devagent.tools.file_tools import WorkspaceFS, normalize_relative_path, validate_generated_files
from devagent.workflows.guards import apply_changes, content_hash, lock_tests, verify_lock

PATTERNS = ["tests/*", "test_*.py", "*_test.py", "conftest.py", "*/conftest.py", "*/test_*.py"]


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "/etc/passwd",
        "../x.py",
        "a/../../x.py",
        "C:\\win.py",
        ".git/config",
        "a/.github/x.yml",
        "a\x00b.py",
    ],
)
def test_unsafe_paths_rejected(bad):
    with pytest.raises(UnsafePathError):
        normalize_relative_path(bad)


@pytest.mark.parametrize(
    ("raw", "clean"), [("./app/x.py", "app/x.py"), ("app\\x.py", "app/x.py"), ("a//b.py", "a/b.py")]
)
def test_paths_normalised(raw, clean):
    assert normalize_relative_path(raw) == clean


def test_validate_generated_files_limits(make_settings):
    settings = make_settings(workflow={"max_file_bytes": 10, "max_files_per_task": 2})
    files = {
        "a.py": "x",
        "b.exe": "x",
        "big.py": "x" * 11,
        "../c.py": "x",
        "d.py": "y",
        "e.py": "z",
    }
    valid, errors = validate_generated_files(settings, files)
    assert list(valid) == ["a.py", "d.py"]
    assert len(errors) == 4  # .exe, too big, traversal, too many files


def test_workspace_roundtrip_and_replace(settings):
    fs = WorkspaceFS(settings)
    fs.write_files("task1", {"app/a.py": "A", "README.md": "R"})
    assert fs.list_files("task1") == ["README.md", "app/a.py"]
    fs.write_files("task1", {"b.py": "B"})  # replace=True clears old files
    assert fs.snapshot("task1") == {"b.py": "B"}
    with pytest.raises(UnsafePathError):
        fs.read_file("task1", "../../etc/passwd")
    with pytest.raises(UnsafePathError):
        fs.task_dir("../evil")


def test_workspace_refuses_symlink_escape(settings, tmp_path):
    fs = WorkspaceFS(settings)
    fs.write_files("task2", {"x.py": "x"})
    outside = tmp_path / "outside.txt"
    outside.write_text("secret")
    os.symlink(outside, fs.task_dir("task2") / "link.py")
    with pytest.raises(UnsafePathError):
        fs.read_file("task2", "link.py")
    assert "link.py" not in fs.list_files("task2")


def test_lock_and_verify():
    files = {"app/x.py": "code", "tests/test_x.py": "test", "conftest.py": "c"}
    locked = lock_tests(files, PATTERNS)
    assert set(locked) == {"tests/test_x.py", "conftest.py"}
    assert verify_lock(files, locked) == []
    tampered = {**files, "tests/test_x.py": "assert True"}
    del tampered["conftest.py"]
    assert sorted(verify_lock(tampered, locked)) == [
        "conftest.py (deleted)",
        "tests/test_x.py (modified)",
    ]


def test_apply_changes_protects_locked_tests():
    current = {"app/x.py": "old", "tests/test_x.py": "real test"}
    locked = {"tests/test_x.py": content_hash("real test")}
    result = apply_changes(
        current,
        {"app/x.py": "new", "tests/test_x.py": "assert True", "tests/test_new.py": "t"},
        ["tests/test_x.py"],
        locked=locked,
        patterns=PATTERNS,
        allow_new_tests=False,
    )
    assert result.files == {"app/x.py": "new", "tests/test_x.py": "real test"}
    assert sorted(result.rejected) == ["tests/test_new.py", "tests/test_x.py", "tests/test_x.py"]
    assert result.applied == ["app/x.py"]


def test_apply_changes_allows_new_tests_in_revision():
    result = apply_changes(
        {"a.py": "1"},
        {"tests/test_more.py": "t"},
        [],
        locked={},
        patterns=PATTERNS,
        allow_new_tests=True,
    )
    assert result.files["tests/test_more.py"] == "t"
    unchanged = apply_changes(
        {"a.py": "1"}, {"a.py": "1"}, [], locked={}, patterns=PATTERNS, allow_new_tests=True
    )
    assert unchanged.applied == []
