from __future__ import annotations

import json

import pytest
from devagent.tools.reports import (
    TestReport,
    parse_bandit,
    parse_coverage,
    parse_junit,
    parse_ruff,
    scan_secrets,
    truncate,
)

PATTERNS = ["tests/*", "test_*.py"]

JUNIT = b"""<?xml version="1.0" encoding="utf-8"?>
<testsuites><testsuite name="pytest" errors="1" failures="1" skipped="1" tests="4" time="0.5">
<testcase classname="tests.test_a" name="test_ok" time="0.1"/>
<testcase classname="tests.test_a" name="test_bad" time="0.1">
  <failure message="AssertionError: assert 1 == 2">trace here</failure></testcase>
<testcase classname="tests.test_a" name="test_err" time="0.1"><error message="ImportError">x</error></testcase>
<testcase classname="tests.test_a" name="test_skip" time="0.1"><skipped message="s"/></testcase>
</testsuite></testsuites>"""


def test_parse_junit():
    result = parse_junit(JUNIT)
    assert (result["total"], result["failed"], result["errors"], result["skipped"]) == (4, 1, 1, 1)
    assert [f.test for f in result["failures"]] == [
        "tests.test_a::test_bad",
        "tests.test_a::test_err",
    ]
    assert result["failures"][0].message.startswith("AssertionError")


def test_parse_junit_rejects_entity_expansion():
    bomb = b"""<?xml version="1.0"?><!DOCTYPE lolz [<!ENTITY lol "lol">
    <!ENTITY lol2 "&lol;&lol;&lol;">]><testsuite tests="1">&lol2;</testsuite>"""
    with pytest.raises(Exception):  # noqa: B017 - defusedxml raises EntitiesForbidden
        parse_junit(bomb)


def test_parse_coverage():
    assert parse_coverage(json.dumps({"totals": {"percent_covered": 87.456}}).encode()) == 87.46
    assert parse_coverage(b"garbage") is None
    assert parse_coverage(b"") is None


def test_parse_bandit_and_ruff():
    bandit = {
        "results": [
            {
                "issue_severity": "HIGH",
                "issue_text": "shell=True",
                "filename": "/workspace/app/run.py",
                "line_number": 3,
                "test_id": "B602",
            }
        ]
    }
    issues = parse_bandit(json.dumps(bandit).encode())
    assert issues[0].severity == "high" and issues[0].file == "app/run.py"
    ruff = [
        {
            "code": "S105",
            "message": "hardcoded password",
            "filename": "./app/x.py",
            "location": {"row": 2},
        },
        {"code": "E501", "message": "long", "filename": "a.py", "location": {"row": 1}},
    ]
    issues = parse_ruff(json.dumps(ruff).encode())
    assert [i.severity for i in issues] == ["medium", "low"]
    assert issues[0].file == "app/x.py" and issues[0].line == 2


def test_secret_scan_finds_real_secrets_only():
    files = {
        "app/config.py": 'SECRET_KEY = "super-secret-value"\nAPI_KEY = os.getenv("API_KEY")\n',
        "app/keys.py": "token = 'ghp_" + "a" * 36 + "'\n",
        "app/ok.py": 'password = "changeme"\n# password = "commented-out"\n',
        "tests/test_auth.py": 'PASSWORD = "test-password-123"\n',
    }
    issues = scan_secrets(files, PATTERNS)
    assert {(i.file, i.line) for i in issues} == {("app/config.py", 1), ("app/keys.py", 1)}
    assert all(i.severity == "high" for i in issues)


def test_truncate_and_summary():
    assert truncate("abc", 10) == "abc"
    text = truncate("x" * 100, 20)
    assert len(text) < 100 and "truncated" in text
    report = TestReport(
        passed=False,
        exit_code=1,
        total=3,
        passed_count=2,
        failed_count=1,
        coverage_percent=80.0,
        timed_out=True,
    )
    assert report.summary() == "FAILED: 2/3 passed, 1 failed, 0 errors, coverage 80.0% (timed out)"
