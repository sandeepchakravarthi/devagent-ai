"""Workflow state and the structured outputs agents exchange."""

from __future__ import annotations

from typing import Any, Literal, TypedDict

from pydantic import BaseModel, Field, field_validator


class PlannedFile(BaseModel):
    path: str
    purpose: str = ""


class Plan(BaseModel):
    summary: str
    requirements: list[str] = Field(default_factory=list)
    files: list[PlannedFile] = Field(default_factory=list)
    steps: list[str] = Field(default_factory=list)
    test_strategy: str = ""
    dependencies: list[str] = Field(default_factory=list)
    risks: list[str] = Field(default_factory=list)

    @field_validator("files", mode="before")
    @classmethod
    def _coerce_files(cls, value: Any) -> Any:
        # Small local models sometimes return a list of plain paths.
        if isinstance(value, list):
            return [{"path": v} if isinstance(v, str) else v for v in value]
        return value


class ReviewIssue(BaseModel):
    severity: Literal["info", "low", "medium", "high", "critical"] = "low"
    message: str
    file: str | None = None
    line: int | None = None
    source: str = "llm"

    @field_validator("severity", mode="before")
    @classmethod
    def _normalise_severity(cls, value: Any) -> Any:
        if isinstance(value, str):
            value = value.strip().lower()
            return {
                "warning": "medium",
                "error": "high",
                "minor": "low",
                "major": "high",
                "blocker": "critical",
            }.get(value, value)
        return value

    @field_validator("line", mode="before")
    @classmethod
    def _coerce_line(cls, value: Any) -> Any:
        if isinstance(value, str):
            return int(value) if value.strip().isdigit() else None
        return value


class LLMReview(BaseModel):
    summary: str = ""
    score: float | None = None
    issues: list[ReviewIssue] = Field(default_factory=list)


class Review(BaseModel):
    approved: bool
    summary: str
    score: float | None = None
    issues: list[ReviewIssue] = Field(default_factory=list)
    blocking_issues: list[ReviewIssue] = Field(default_factory=list)
    tools_run: list[str] = Field(default_factory=list)


Decision = Literal["approve", "revise", "reject"]


class HumanDecision(BaseModel):
    decision: Decision
    feedback: str = ""
    by: str = ""


class WorkflowState(TypedDict, total=False):
    task_id: str
    title: str
    request: str
    selection: dict[str, Any]
    tokens_used: int
    plan: dict[str, Any]
    plan_revisions: int
    plan_feedback: str
    plan_decision: str
    files: dict[str, str]
    locked_tests: dict[str, str]
    test_report: dict[str, Any]
    debug_attempts: int
    last_failure: str
    last_fix_summary: str
    review: dict[str, Any]
    review_rounds: int
    review_next: str
    human_feedback: str
    pr_decision: str
    approved_by: str
    pr: dict[str, Any]
    status: str
    error: str
