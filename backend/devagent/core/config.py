"""Typed application configuration.

All non-secret settings come from ``config/config.<env>.json``. Secrets never
live in JSON: the JSON only names the environment variable that holds them
(for example ``"api_key_env": "OPENAI_API_KEY"``) and :func:`get_secret`
reads the value at runtime.

Selection order for the config file:

1. ``DEVAGENT_CONFIG_PATH`` (explicit file)
2. ``config/config.<DEVAGENT_ENV>.json`` (``DEVAGENT_ENV`` defaults to ``dev``)
"""

from __future__ import annotations

import json
import os
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from dotenv import load_dotenv
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from devagent.core.exceptions import ConfigError

AgentName = Literal["planner", "developer", "debugger", "reviewer"]
LLM_AGENTS: tuple[AgentName, ...] = ("planner", "developer", "debugger", "reviewer")
Severity = Literal["info", "low", "medium", "high", "critical"]
SEVERITY_ORDER: dict[str, int] = {"info": 0, "low": 1, "medium": 2, "high": 3, "critical": 4}


class _Strict(BaseModel):
    """Base model that rejects unknown keys, so typos in JSON fail fast."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class AppConfig(_Strict):
    name: str
    environment: Literal["dev", "prod", "test"]
    debug: bool
    host: str
    port: int = Field(ge=1, le=65535)
    api_prefix: str
    cors_origins: list[str]
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"]
    log_format: Literal["console", "json"]


class PathsConfig(_Strict):
    workspace_root: Path
    logs_dir: Path
    prompts_dir: Path


class DatabaseConfig(_Strict):
    url_env: str
    echo: bool
    pool_size: int = Field(ge=1)
    auto_create_tables: bool


class RedisConfig(_Strict):
    url_env: str
    key_prefix: str
    short_term_ttl_seconds: int = Field(ge=60)
    max_messages_per_agent: int = Field(ge=1)


class AuthConfig(_Strict):
    jwt_secret_env: str
    jwt_algorithm: Literal["HS256", "HS384", "HS512"]
    access_token_expire_minutes: int = Field(ge=1)
    bootstrap_admin_email_env: str
    bootstrap_admin_password_env: str
    min_password_length: int = Field(ge=8)


class RBACConfig(_Strict):
    roles: dict[str, list[str]]
    default_role: str

    @model_validator(mode="after")
    def _default_role_exists(self) -> RBACConfig:
        if self.default_role not in self.roles:
            raise ValueError(f"rbac.default_role '{self.default_role}' is not in rbac.roles")
        if "admin" not in self.roles:
            raise ValueError("rbac.roles must define an 'admin' role")
        return self


Provider = Literal["ollama", "openai", "anthropic", "gemini", "groq", "openai_compatible"]


class ModelConfig(_Strict):
    provider: Provider
    model: str
    api_base: str | None = None
    api_key_env: str | None = None
    local: bool = False
    display_name: str | None = None
    # Provider-specific options passed through to the model call, e.g. for
    # Ollama: {"num_ctx": 16384, "repeat_penalty": 1.1}.
    extra_params: dict[str, Any] = Field(default_factory=dict)

    @field_validator("extra_params")
    @classmethod
    def _no_reserved_params(cls, value: dict[str, Any]) -> dict[str, Any]:
        reserved = {"model", "messages", "api_key", "api_base", "timeout"}
        clash = reserved & set(value)
        if clash:
            raise ValueError(f"extra_params may not set {sorted(clash)}")
        return value

    @model_validator(mode="after")
    def _check_provider_fields(self) -> ModelConfig:
        if self.provider in {"ollama", "openai_compatible"} and not self.api_base:
            raise ValueError(f"provider '{self.provider}' requires 'api_base'")
        if self.provider in {"openai", "anthropic", "gemini", "groq"} and not self.api_key_env:
            raise ValueError(f"provider '{self.provider}' requires 'api_key_env'")
        return self


class AgentLLMConfig(_Strict):
    model: str | None = None
    fallback_models: list[str] = Field(default_factory=list)
    temperature: float = Field(ge=0.0, le=2.0)
    max_tokens: int = Field(ge=64)


class LLMConfig(_Strict):
    default_model: str
    allow_user_override: bool
    request_timeout_seconds: float = Field(gt=0)
    max_retries: int = Field(ge=0)
    retry_backoff_seconds: float = Field(ge=0)
    max_parse_retries: int = Field(ge=0)
    models: dict[str, ModelConfig]
    agents: dict[AgentName, AgentLLMConfig]

    @model_validator(mode="after")
    def _check_model_refs(self) -> LLMConfig:
        if self.default_model not in self.models:
            raise ValueError(f"llm.default_model '{self.default_model}' is not in llm.models")
        missing = [a for a in LLM_AGENTS if a not in self.agents]
        if missing:
            raise ValueError(f"llm.agents is missing: {', '.join(missing)}")
        for agent, cfg in self.agents.items():
            for ref in [cfg.model, *cfg.fallback_models]:
                if ref is not None and ref not in self.models:
                    raise ValueError(f"llm.agents.{agent} references unknown model '{ref}'")
        return self


class WorkflowConfig(_Strict):
    max_plan_revisions: int = Field(ge=0)
    max_debug_attempts: int = Field(ge=0, le=20)
    max_review_rounds: int = Field(ge=0, le=10)
    max_total_tokens_per_task: int = Field(ge=1000)
    require_plan_approval: bool
    require_pr_approval: bool
    lock_tests_after_generation: bool
    test_file_patterns: list[str]
    max_files_per_task: int = Field(ge=1)
    max_file_bytes: int = Field(ge=1)
    allowed_file_extensions: list[str]
    min_tests_required: int = Field(ge=0)


class SandboxConfig(_Strict):
    image: str
    dockerfile: Path
    build_context: Path
    auto_build_image: bool
    docker_host_env: str
    runtime: str | None
    cpu_limit: float = Field(gt=0, le=16)
    memory_limit: str
    pids_limit: int = Field(ge=16)
    timeout_seconds: int = Field(ge=5)
    workdir: str
    workspace_tmpfs_size: str
    tmp_tmpfs_size: str
    user: str
    network_disabled: bool
    allow_dependency_install: bool
    install_network: str
    install_timeout_seconds: int = Field(ge=10)
    allowed_packages: list[str]
    pytest_args: list[str]
    max_output_chars: int = Field(ge=1000)

    @field_validator("user")
    @classmethod
    def _non_root(cls, value: str) -> str:
        uid = value.split(":", 1)[0]
        if uid in {"0", "root"}:
            raise ValueError("sandbox.user must not be root")
        return value


class ReviewConfig(_Strict):
    run_bandit: bool
    run_ruff: bool
    run_secret_scan: bool
    llm_review: bool
    block_on_severity: Severity
    min_coverage_percent: float = Field(ge=0, le=100)
    coverage_issue_severity: Severity


class GitHubConfig(_Strict):
    api_url: str
    token_env: str
    owner: str
    repo: str
    base_branch: str
    branch_prefix: str
    target_dir: str
    draft_pr: bool
    labels: list[str]
    request_timeout_seconds: float = Field(gt=0)


class ToolsConfig(_Strict):
    transport: Literal["mcp", "direct"]
    mcp_server_name: str


class MemoryConfig(_Strict):
    short_term_backend: Literal["redis", "memory"]
    long_term_enabled: bool
    max_lessons_in_prompt: int = Field(ge=0)


class RunnerConfig(_Strict):
    max_concurrent_tasks: int = Field(ge=1)


class CheckpointerConfig(_Strict):
    backend: Literal["postgres", "memory"]
    url_env: str


class MonitoringConfig(_Strict):
    langsmith_enabled: bool
    langsmith_project: str
    langsmith_api_key_env: str
    langsmith_endpoint: str
    otel_enabled: bool
    otel_service_name: str
    otel_exporter: Literal["otlp", "console", "none"]
    otel_endpoint: str


class Settings(_Strict):
    app: AppConfig
    paths: PathsConfig
    database: DatabaseConfig
    redis: RedisConfig
    auth: AuthConfig
    rbac: RBACConfig
    llm: LLMConfig
    workflow: WorkflowConfig
    sandbox: SandboxConfig
    review: ReviewConfig
    github: GitHubConfig
    tools: ToolsConfig
    memory: MemoryConfig
    runner: RunnerConfig
    checkpointer: CheckpointerConfig
    monitoring: MonitoringConfig

    # Filled in by the loader, not by JSON.
    project_root: Path = Field(default=Path("."), exclude=True)
    source_file: Path | None = Field(default=None, exclude=True)

    def resolve_path(self, path: Path) -> Path:
        """Resolve a configured path relative to the project root."""
        return path if path.is_absolute() else (self.project_root / path).resolve()

    @property
    def workspace_root(self) -> Path:
        return self.resolve_path(self.paths.workspace_root)

    @property
    def prompts_dir(self) -> Path:
        return self.resolve_path(self.paths.prompts_dir)

    @property
    def logs_dir(self) -> Path:
        return self.resolve_path(self.paths.logs_dir)


def find_project_root() -> Path:
    """Locate the repository root (the folder that contains ``config/``)."""
    env_root = os.getenv("DEVAGENT_ROOT")
    if env_root:
        return Path(env_root).resolve()
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / "config").is_dir() and (parent / "backend").is_dir():
            return parent
    return Path.cwd().resolve()


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """Recursively merge ``override`` into a copy of ``base``."""
    merged = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def config_file_path(project_root: Path | None = None) -> Path:
    root = project_root or find_project_root()
    explicit = os.getenv("DEVAGENT_CONFIG_PATH")
    if explicit:
        path = Path(explicit)
        return path if path.is_absolute() else (root / path).resolve()
    env = os.getenv("DEVAGENT_ENV", "dev").strip() or "dev"
    return root / "config" / f"config.{env}.json"


def load_settings(
    path: Path | None = None,
    overrides: dict[str, Any] | None = None,
    project_root: Path | None = None,
) -> Settings:
    """Load, merge and validate the configuration file."""
    root = project_root or find_project_root()
    load_dotenv(root / ".env", override=False)
    file_path = path or config_file_path(root)
    if not file_path.is_file():
        raise ConfigError(
            f"Config file not found: {file_path}. Set DEVAGENT_ENV (dev|prod) "
            "or DEVAGENT_CONFIG_PATH."
        )
    try:
        raw = json.loads(file_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ConfigError(f"Invalid JSON in {file_path}: {exc}") from exc
    if overrides:
        raw = deep_merge(raw, overrides)
    try:
        settings = Settings.model_validate(raw)
    except ValidationError as exc:
        raise ConfigError(f"Invalid configuration in {file_path}:\n{exc}") from exc
    return settings.model_copy(update={"project_root": root, "source_file": file_path})


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Process-wide settings singleton."""
    return load_settings()


def get_secret(env_name: str | None, *, required: bool = True) -> str | None:
    """Read a secret from the environment by the name the config gives."""
    if not env_name:
        if required:
            raise ConfigError("No environment variable name configured for a required secret")
        return None
    value = os.getenv(env_name, "").strip()
    if not value:
        if required:
            raise ConfigError(f"Required environment variable '{env_name}' is not set")
        return None
    return value
