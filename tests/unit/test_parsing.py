from __future__ import annotations

import pytest
from devagent.core.exceptions import LLMOutputParseError
from devagent.llm.parsing import (
    extract_json,
    json_candidates,
    parse_deletions,
    parse_file_blocks,
)


def test_extract_json_plain_fenced_and_wrapped():
    assert extract_json('{"a": 1}') == {"a": 1}
    assert extract_json('Sure!\n```json\n{"a": {"b": [1, 2]}}\n```\nDone') == {"a": {"b": [1, 2]}}
    assert extract_json('The plan is {"summary": "x"} as requested.') == {"summary": "x"}


def test_extract_json_skips_invalid_braces():
    assert extract_json('use {braces} then {"ok": true}') == {"ok": True}


def test_extract_json_fails_cleanly():
    with pytest.raises(LLMOutputParseError):
        extract_json("no json here")
    with pytest.raises(LLMOutputParseError):
        extract_json("[1, 2, 3]")


def test_parse_file_blocks_basic_and_fenced():
    text = (
        "Here you go:\n"
        "=== FILE: app/main.py ===\n"
        "```python\nprint('hi')\n```\n"
        "=== END FILE ===\n"
        "=== FILE: `tests/test_main.py` ===\n"
        "def test_x():\n    assert 1 == 1\n"
        "=== END FILE ===\n"
    )
    files = parse_file_blocks(text)
    assert files == {
        "app/main.py": "print('hi')\n",
        "tests/test_main.py": "def test_x():\n    assert 1 == 1\n",
    }


def test_parse_file_blocks_keeps_inner_markdown():
    readme = "# Title\n\n```bash\npip install x\n```\n\nMore text\n"
    files = parse_file_blocks(f"=== FILE: README.md ===\n{readme}=== END FILE ===")
    assert files["README.md"] == readme


def test_parse_deletions():
    assert parse_deletions("=== DELETE: old.py ===\nxx") == ["old.py"]


def test_unterminated_last_block_is_recovered():
    """Seen with qwen2.5-coder:1.5b: last block closed with a fence and prose, no END marker."""
    text = (
        "=== FILE: app/p.py ===\ndef f():\n    return 1\n=== END FILE ===\n\n"
        "=== FILE: tests/p_test.py ===\nfrom app.p import f\n\n\ndef test_f():\n"
        "    assert f() == 1\n```\n\nThis solution includes a function and a test."
    )
    files = parse_file_blocks(text)
    assert files["tests/p_test.py"] == (
        "from app.p import f\n\n\ndef test_f():\n    assert f() == 1\n"
    )
    assert parse_file_blocks(text, allow_unterminated=False) == {
        "app/p.py": "def f():\n    return 1\n"
    }


def test_missing_end_marker_between_blocks():
    text = "=== FILE: a.py ===\nA = 1\n=== FILE: b.py ===\n```python\nB = 2\n```\n=== END FILE ==="
    assert parse_file_blocks(text) == {"a.py": "A = 1\n", "b.py": "B = 2\n"}


def test_empty_init_files_are_kept():
    text = "=== FILE: app/__init__.py ===\n=== END FILE ===\n=== FILE: x.py ===\n\n=== END FILE ==="
    assert parse_file_blocks(text) == {"app/__init__.py": "\n"}


def test_lone_fences_are_removed_but_balanced_ones_kept():
    """Seen with qwen2.5-coder:1.5b: a closing fence with no opening fence."""
    lone_close = "=== FILE: m.py ===\nX = 1\n```\n=== END FILE ==="
    lone_open = "=== FILE: n.py ===\n```python\nY = 2\n=== END FILE ==="
    readme = "# Title\n\n```bash\nmake test\n```\n"
    balanced = f"=== FILE: README.md ===\n{readme}=== END FILE ==="
    files = parse_file_blocks("\n".join([lone_close, lone_open, balanced]))
    assert files == {"m.py": "X = 1\n", "n.py": "Y = 2\n", "README.md": readme}


def test_malformed_outer_object_is_repaired_not_replaced_by_nested_one():
    """Seen with qwen2.5-coder:1.5b: trailing commas broke the outer plan object."""
    text = (
        '{"summary": "Login API", "files": [{"path": "app/main.py", "purpose": "app"},],'
        ' "steps": ["a", "b",], "done": True,}'
    )
    candidates = json_candidates(text)
    assert candidates[0]["summary"] == "Login API"
    assert candidates[0]["done"] is True
    assert {"path": "app/main.py", "purpose": "app"} in candidates


def test_json_candidates_prefer_complete_objects():
    text = 'noise {"a": 1} then ```json\n{"a": 1, "b": {"c": 2}}\n```'
    assert json_candidates(text)[0] == {"a": 1, "b": {"c": 2}}
