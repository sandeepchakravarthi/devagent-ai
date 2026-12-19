"""Report models and parsers for sandbox output.

Everything parsed here was produced inside the sandbox by generated code, so
it is untrusted: XML goes through ``defusedxml``, sizes are capped, and the
pass/fail decision uses the process exit code, not the report contents.
"""

from __future__ import annotations

import fnmatch
import json
import re
from typing import Any, Literal

from defusedxml import ElementTree as SafeET
from pydantic import BaseModel, Field

IssueSeverity = Literal["info", "low", "medium", "high", "critical"]
MAX_REPORT_BYTES = 5_000_000


class TestFailure(BaseModel):
    test: str
    message: str
    details: str = ""


class TestReport(BaseModel):
    __test__ = False  # stop pytest from collecting this model

    passed: bool
    exit_code: int
    total: int = 0
    passed_count: int = 0
    failed_count: int = 0
    error_count: int = 0
    skipped_count: int = 0
    coverage_percent: float | None = None
    duration_seconds: float = 0.0
    timed_out: bool = False
    failures: list[TestFailure] = Field(default_factory=list)
    output: str = ""
    notes: list[str] = Field(default_factory=list)

    def summary(self) -> str:
        cov = "n/a" if self.coverage_percent is None else f"{self.coverage_percent:.1f}%"
        state = "PASSED" if self.passed else "FAILED"
        return (
            f"{state}: {self.passed_count}/{self.total} passed, {self.failed_count} failed, "
            f"{self.error_count} errors, coverage {cov}"
            + (" (timed out)" if self.timed_out else "")
        )


class Issue(BaseModel):
    source: str
    severity: IssueSeverity
    message: str
    file: str | None = None
    line: int | None = None
    code: str | None = None


class StaticAnalysisReport(BaseModel):
    issues: list[Issue] = Field(default_factory=list)
    tools_run: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)


def truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    half = limit // 2
    return text[:half] + f"\n... [{len(text) - limit} characters truncated] ...\n" + text[-half:]


def parse_junit(xml_bytes: bytes) -> dict[str, Any]:
    """Return counts and failures from a JUnit XML report."""
    result: dict[str, Any] = {
        "total": 0,
        "failed": 0,
        "errors": 0,
        "skipped": 0,
        "time": 0.0,
        "failures": [],
    }
    if not xml_bytes or len(xml_bytes) > MAX_REPORT_BYTES:
        return result
    root = SafeET.fromstring(xml_bytes)
    suites = [root] if root.tag == "testsuite" else list(root.iter("testsuite"))
    for suite in suites:
        result["total"] += int(suite.get("tests", 0))
        result["failed"] += int(suite.get("failures", 0))
        result["errors"] += int(suite.get("errors", 0))
        result["skipped"] += int(suite.get("skipped", 0))
        result["time"] += float(suite.get("time", 0.0) or 0.0)
        for case in suite.iter("testcase"):
            for kind in ("failure", "error"):
                node = case.find(kind)
                if node is not None:
                    name = f"{case.get('classname', '')}::{case.get('name', '')}".strip(":")
                    result["failures"].append(
                        TestFailure(
                            test=name,
                            message=(node.get("message") or kind)[:1000],
                            details=(node.text or "")[:4000],
                        )
                    )
    return result


def parse_coverage(json_bytes: bytes) -> float | None:
    if not json_bytes or len(json_bytes) > MAX_REPORT_BYTES:
        return None
    try:
        data = json.loads(json_bytes)
        return round(float(data["totals"]["percent_covered"]), 2)
    except (ValueError, KeyError, TypeError):
        return None


_BANDIT_SEVERITY: dict[str, IssueSeverity] = {"LOW": "low", "MEDIUM": "medium", "HIGH": "high"}


def parse_bandit(json_bytes: bytes) -> list[Issue]:
    if not json_bytes or len(json_bytes) > MAX_REPORT_BYTES:
        return []
    data = json.loads(json_bytes)
    issues = []
    for item in data.get("results", []):
        issues.append(
            Issue(
                source="bandit",
                severity=_BANDIT_SEVERITY.get(str(item.get("issue_severity", "")).upper(), "low"),
                message=str(item.get("issue_text", ""))[:500],
                file=_strip_workdir(item.get("filename")),
                line=item.get("line_number"),
                code=item.get("test_id"),
            )
        )
    return issues


def parse_ruff(json_bytes: bytes) -> list[Issue]:
    if not json_bytes or len(json_bytes) > MAX_REPORT_BYTES:
        return []
    data = json.loads(json_bytes)
    issues = []
    for item in data:
        code = str(item.get("code") or "")
        severity: IssueSeverity = "medium" if code.startswith(("S", "F8", "B")) else "low"
        location = item.get("location") or {}
        issues.append(
            Issue(
                source="ruff",
                severity=severity,
                message=str(item.get("message", ""))[:500],
                file=_strip_workdir(item.get("filename")),
                line=location.get("row"),
                code=code or None,
            )
        )
    return issues


def _strip_workdir(path: Any) -> str | None:
    if not path:
        return None
    text = str(path)
    for prefix in ("/workspace/", "./"):
        if text.startswith(prefix):
            text = text[len(prefix) :]
    return text


_SECRET_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("private-key", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----")),
    ("aws-access-key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("github-token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}\b")),
    ("openai-key", re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b")),
    (
        "hardcoded-secret",
        re.compile(
            r"""(?ix)
            \b[\w]*(?:secret|password|passwd|api_?key|token|private_?key)[\w]*\s*[:=]\s*
            (?P<q>["'])(?P<value>[^"'\n]{6,})(?P=q)
            """
        ),
    ),
]
_PLACEHOLDER_RE = re.compile(
    r"(?i)^(?:<.*>|\$\{.*\}|x+|\*+|changeme|change-me|your[-_].*|example.*)$"
)


def scan_secrets(files: dict[str, str], test_patterns: list[str]) -> list[Issue]:
    """Find hardcoded credentials in non-test source files."""
    issues: list[Issue] = []
    for path, content in files.items():
        if is_test_path(path, test_patterns):
            continue
        for lineno, line in enumerate(content.splitlines(), start=1):
            stripped = line.strip()
            if stripped.startswith("#"):
                continue
            for name, pattern in _SECRET_PATTERNS:
                match = pattern.search(line)
                if not match:
                    continue
                if name == "hardcoded-secret":
                    value = match.group("value")
                    if _PLACEHOLDER_RE.match(value) or "environ" in line or "getenv" in line:
                        continue
                issues.append(
                    Issue(
                        source="secret-scan",
                        severity="high",
                        message=f"Possible hardcoded secret ({name}). Read it from an "
                        "environment variable or settings instead.",
                        file=path,
                        line=lineno,
                        code=name,
                    )
                )
                break
    return issues


def is_test_path(path: str, patterns: list[str]) -> bool:
    name = path.rsplit("/", 1)[-1]
    return any(fnmatch.fnmatch(path, p) or fnmatch.fnmatch(name, p) for p in patterns)
