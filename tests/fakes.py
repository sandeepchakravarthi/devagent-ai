"""Test doubles: a scripted LLM and an in-memory sandbox."""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

from devagent.tools.reports import Issue, StaticAnalysisReport, TestFailure, TestReport

TRUNCATED = "<<TRUNCATED>>"

AGENT_MARKERS = {
    "Planner agent": "planner",
    "Developer agent": "developer",
    "Debugging agent": "debugger",
    "Review agent": "reviewer",
}


def file_blocks(files: dict[str, str], trailer: str = "") -> str:
    body = "\n".join(f"=== FILE: {p} ===\n{c}\n=== END FILE ===" for p, c in files.items())
    return body + ("\n" + trailer if trailer else "")


def plan_json(summary: str = "Calculator module", files: list[str] | None = None) -> str:
    return json.dumps(
        {
            "summary": summary,
            "requirements": ["add numbers"],
            "files": [{"path": p, "purpose": "x"} for p in (files or ["app/calc.py"])],
            "steps": ["write calc", "write tests"],
            "test_strategy": "unit tests",
            "dependencies": [],
            "risks": [],
        }
    )


def review_json(issues: list[dict[str, Any]] | None = None, score: float = 8) -> str:
    return (
        "Here is my review:\n```json\n"
        + json.dumps({"summary": "Looks reasonable.", "score": score, "issues": issues or []})
        + "\n```"
    )


GOOD_FILES = {
    "app/__init__.py": "",
    "app/calc.py": "def add(a: int, b: int) -> int:\n    return a + b\n",
    "tests/test_calc.py": "from app.calc import add\n\n\ndef test_add():\n    assert add(2, 3) == 5\n",
}
BUGGY_FILES = {**GOOD_FILES, "app/calc.py": "def add(a, b):\n    return a - b  # BUG\n"}


class ScriptedLLM:
    """A LiteLLM-compatible ``acompletion`` with per-agent scripted answers."""

    def __init__(self, script: dict[str, list[str | Callable[[list[dict[str, str]]], str]]]):
        self.script = {k: list(v) for k, v in script.items()}
        self.calls: dict[str, int] = defaultdict(int)
        self.models: list[str] = []
        self.messages: dict[str, list[list[dict[str, str]]]] = defaultdict(list)

    async def __call__(self, **kwargs: Any) -> Any:
        messages = kwargs["messages"]
        self.models.append(kwargs["model"])
        system = messages[0]["content"]
        agent = next((a for marker, a in AGENT_MARKERS.items() if marker in system), "unknown")
        self.calls[agent] += 1
        self.messages[agent].append(messages)
        queue = self.script.get(agent)
        if not queue:
            raise AssertionError(f"No scripted answer left for {agent}")
        answer = queue.pop(0) if len(queue) > 1 else queue[0]
        text = answer(messages) if callable(answer) else answer
        finish_reason = "stop"
        if text.startswith(TRUNCATED):  # simulate hitting max_tokens
            text, finish_reason = text[len(TRUNCATED) :], "length"
        return SimpleNamespace(
            choices=[
                SimpleNamespace(message=SimpleNamespace(content=text), finish_reason=finish_reason)
            ],
            usage=SimpleNamespace(prompt_tokens=100, completion_tokens=50),
            _hidden_params={"response_cost": 0.001},
        )


class FakeExecutor:
    """Pretends to run pytest: fails if any non-test source contains ``BUG``."""

    def __init__(self, static_issues: list[Issue] | None = None, coverage: float = 95.0):
        self.static_issues = static_issues or []
        self.coverage = coverage
        self.test_runs: list[dict[str, str]] = []

    async def run_tests(self, files: dict[str, str]) -> TestReport:
        self.test_runs.append(dict(files))
        buggy = [p for p, c in files.items() if "BUG" in c and not p.startswith("tests/")]
        tests = [p for p in files if p.startswith("tests/")]
        if buggy:
            return TestReport(
                passed=False,
                exit_code=1,
                total=len(tests),
                failed_count=1,
                failures=[
                    TestFailure(
                        test="tests/test_calc.py::test_add",
                        message="AssertionError: assert -1 == 5",
                    )
                ],
                output="FAILED tests/test_calc.py::test_add - AssertionError",
                coverage_percent=self.coverage,
            )
        return TestReport(
            passed=True,
            exit_code=0,
            total=len(tests),
            passed_count=len(tests),
            coverage_percent=self.coverage,
        )

    async def run_static_analysis(self, files: dict[str, str]) -> StaticAnalysisReport:
        return StaticAnalysisReport(issues=list(self.static_issues), tools_run=["bandit", "ruff"])
