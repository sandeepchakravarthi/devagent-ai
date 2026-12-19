"""Request and response models for the HTTP API."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field

from devagent.llm.gateway import ModelSelection


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=200)


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str
    role: str
    is_active: bool
    created_at: datetime


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"  # noqa: S105 - OAuth token type, not a secret
    expires_in: int
    user: UserOut
    permissions: list[str]


class UserCreate(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=72)
    role: str


class UserUpdate(BaseModel):
    role: str | None = None
    is_active: bool | None = None


class TaskCreate(BaseModel):
    prompt: str = Field(min_length=10, max_length=20_000)
    title: str | None = Field(default=None, max_length=200)
    model_selection: ModelSelection | None = None


class TaskSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    title: str
    status: str
    pending_approval: str | None
    created_by: int
    created_by_email: str | None = None
    pr_url: str | None
    debug_attempts: int
    prompt_tokens: int
    completion_tokens: int
    cost_usd: float
    created_at: datetime
    updated_at: datetime


class TaskDetail(TaskSummary):
    prompt: str
    model_selection: dict[str, Any]
    plan: dict[str, Any] | None
    files: dict[str, Any] | None
    test_report: dict[str, Any] | None
    review: dict[str, Any] | None
    pr_number: int | None
    branch: str | None
    error: str | None
    review_rounds: int
    completed_at: datetime | None


class DecisionRequest(BaseModel):
    stage: Literal["plan", "pr"]
    decision: Literal["approve", "revise", "reject"]
    feedback: str = Field(default="", max_length=5000)


class EventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    agent: str
    kind: str
    message: str
    data: dict[str, Any] | None
    created_at: datetime


class LLMCallOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    agent: str
    model_key: str
    provider: str
    prompt_tokens: int
    completion_tokens: int
    cost_usd: float
    latency_ms: int
    success: bool
    error: str | None
    created_at: datetime


class ModelInfo(BaseModel):
    key: str
    provider: str
    model: str
    display_name: str
    local: bool
    available: bool


class ModelsResponse(BaseModel):
    default_model: str
    allow_user_override: bool
    can_override: bool
    models: list[ModelInfo]
    agents: dict[str, dict[str, Any]]
