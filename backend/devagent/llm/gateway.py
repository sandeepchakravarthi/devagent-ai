"""Provider-agnostic LLM gateway.

One wrapper for local (Ollama, any OpenAI-compatible server) and cloud
(OpenAI, Anthropic, Gemini, Groq) models, built on LiteLLM. Which model each
agent uses comes from config, and a user may override it per task when
``llm.allow_user_override`` is true and their role has ``model:override``.

For every call the gateway:

* picks the model chain: task override -> agent default -> global default,
  followed by the agent's ``fallback_models``;
* retries transient errors with backoff, then moves to the next model;
* enforces the per-task token budget;
* records token usage, cost and latency through a :class:`UsageRecorder`.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

from pydantic import BaseModel, Field

from devagent.core.config import LLM_AGENTS, ModelConfig, Settings, get_secret
from devagent.core.exceptions import (
    ConfigError,
    LLMError,
    ModelNotAllowedError,
    TokenBudgetExceeded,
)

logger = logging.getLogger(__name__)

CompletionFn = Callable[..., Awaitable[Any]]

_LITELLM_PREFIX = {
    "ollama": "ollama_chat",
    "openai": "openai",
    "anthropic": "anthropic",
    "gemini": "gemini",
    "groq": "groq",
    "openai_compatible": "openai",
}


class ModelSelection(BaseModel):
    """Per-task model choice made by the user (all fields optional)."""

    default_model: str | None = None
    agents: dict[str, str] = Field(default_factory=dict)

    def is_empty(self) -> bool:
        return self.default_model is None and not self.agents


@dataclass(frozen=True)
class LLMUsage:
    model_key: str
    provider: str
    prompt_tokens: int
    completion_tokens: int
    cost_usd: float
    latency_ms: int

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens


@dataclass(frozen=True)
class LLMResult:
    text: str
    usage: LLMUsage
    truncated: bool = False  # the model hit max_tokens before finishing


class UsageRecorder(Protocol):
    async def record(
        self,
        *,
        task_id: str,
        agent: str,
        usage: LLMUsage | None,
        model_key: str,
        success: bool,
        error: str | None,
    ) -> None: ...


class NullRecorder:
    async def record(self, **_: Any) -> None:
        return None


@dataclass
class TokenBudget:
    """Tracks tokens used by one task across all agents and calls."""

    limit: int
    used: int = 0
    by_agent: dict[str, int] = field(default_factory=dict)

    def ensure_available(self) -> None:
        if self.used >= self.limit:
            raise TokenBudgetExceeded(f"Token budget exhausted ({self.used}/{self.limit} tokens)")

    def add(self, agent: str, tokens: int) -> None:
        self.used += tokens
        self.by_agent[agent] = self.by_agent.get(agent, 0) + tokens


def validate_selection(
    settings: Settings, selection: ModelSelection | None, *, may_override: bool
) -> ModelSelection:
    """Reject unknown models, unknown agents and overrides the user may not make."""
    selection = selection or ModelSelection()
    if selection.is_empty():
        return selection
    if not settings.llm.allow_user_override:
        raise ModelNotAllowedError("Model overrides are disabled in the configuration")
    if not may_override:
        raise ModelNotAllowedError("Your role is not allowed to choose models")
    refs = [selection.default_model] if selection.default_model else []
    for agent, model in selection.agents.items():
        if agent not in LLM_AGENTS:
            raise ModelNotAllowedError(f"Unknown agent '{agent}'")
        refs.append(model)
    for ref in refs:
        if ref not in settings.llm.models:
            raise ModelNotAllowedError(f"Unknown model '{ref}'")
    return selection


class LLMGateway:
    def __init__(
        self,
        settings: Settings,
        *,
        completion_fn: CompletionFn | None = None,
        recorder: UsageRecorder | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._settings = settings
        self._completion_fn = completion_fn
        self._recorder: UsageRecorder = recorder or NullRecorder()
        self._sleep = sleep

    # ------------------------------------------------------------------ models
    def model_chain(self, agent: str, selection: ModelSelection | None = None) -> list[str]:
        """Ordered, de-duplicated list of model keys to try for ``agent``."""
        cfg = self._settings.llm.agents.get(agent)  # type: ignore[call-overload]
        if cfg is None:
            raise ConfigError(f"No LLM configuration for agent '{agent}'")
        selection = selection or ModelSelection()
        primary = (
            selection.agents.get(agent)
            or selection.default_model
            or cfg.model
            or self._settings.llm.default_model
        )
        chain: list[str] = []
        for key in [primary, *cfg.fallback_models]:
            if key not in chain:
                chain.append(key)
        return chain

    def litellm_kwargs(self, model_key: str) -> dict[str, Any]:
        model: ModelConfig = self._settings.llm.models[model_key]
        kwargs: dict[str, Any] = {"model": f"{_LITELLM_PREFIX[model.provider]}/{model.model}"}
        if model.api_base:
            kwargs["api_base"] = model.api_base
        if model.api_key_env:
            kwargs["api_key"] = get_secret(
                model.api_key_env, required=model.provider != "openai_compatible"
            )
        if model.provider == "openai_compatible" and not kwargs.get("api_key"):
            kwargs["api_key"] = "not-needed"  # local servers ignore the key
        kwargs.update(model.extra_params)
        return kwargs

    def _completion(self) -> CompletionFn:
        if self._completion_fn is None:
            import litellm  # imported lazily: it is slow to import

            litellm.drop_params = True  # ignore params a provider does not support
            self._completion_fn = litellm.acompletion
        return self._completion_fn

    # -------------------------------------------------------------------- call
    async def complete(
        self,
        *,
        agent: str,
        messages: list[dict[str, str]],
        task_id: str,
        budget: TokenBudget,
        selection: ModelSelection | None = None,
    ) -> LLMResult:
        budget.ensure_available()
        agent_cfg = self._settings.llm.agents[agent]  # type: ignore[index]
        errors: list[str] = []
        for model_key in self.model_chain(agent, selection):
            try:
                base_kwargs = self.litellm_kwargs(model_key)
            except ConfigError as exc:
                errors.append(f"{model_key}: {exc}")
                logger.warning("Skipping model %s: %s", model_key, exc)
                continue
            attempts = self._settings.llm.max_retries + 1
            for attempt in range(1, attempts + 1):
                started = time.perf_counter()
                try:
                    response = await self._completion()(
                        **base_kwargs,
                        messages=messages,
                        temperature=agent_cfg.temperature,
                        max_tokens=agent_cfg.max_tokens,
                        timeout=self._settings.llm.request_timeout_seconds,
                    )
                    text = _extract_text(response)
                    if not text.strip():
                        raise LLMError("Model returned an empty response")
                except TokenBudgetExceeded:
                    raise
                except Exception as exc:  # provider errors vary widely
                    message = f"{type(exc).__name__}: {exc}"[:500]
                    errors.append(f"{model_key} (attempt {attempt}): {message}")
                    logger.warning("LLM call failed for %s/%s: %s", agent, model_key, message)
                    await self._recorder.record(
                        task_id=task_id,
                        agent=agent,
                        usage=None,
                        model_key=model_key,
                        success=False,
                        error=message,
                    )
                    if attempt < attempts and _is_retryable(exc):
                        await self._sleep(self._settings.llm.retry_backoff_seconds * attempt)
                        continue
                    break
                usage = self._usage(model_key, response, started)
                budget.add(agent, usage.total_tokens)
                await self._recorder.record(
                    task_id=task_id,
                    agent=agent,
                    usage=usage,
                    model_key=model_key,
                    success=True,
                    error=None,
                )
                truncated = _finish_reason(response) == "length"
                return LLMResult(text=text, usage=usage, truncated=truncated)
        raise LLMError(f"All models failed for agent '{agent}': " + " | ".join(errors[-6:]))

    def _usage(self, model_key: str, response: Any, started: float) -> LLMUsage:
        usage = _get(response, "usage") or {}
        prompt_tokens = int(_get(usage, "prompt_tokens") or 0)
        completion_tokens = int(_get(usage, "completion_tokens") or 0)
        return LLMUsage(
            model_key=model_key,
            provider=self._settings.llm.models[model_key].provider,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            cost_usd=_cost(response),
            latency_ms=int((time.perf_counter() - started) * 1000),
        )


def _get(obj: Any, key: str) -> Any:
    if obj is None:
        return None
    if isinstance(obj, dict):
        return obj.get(key)
    return getattr(obj, key, None)


def _finish_reason(response: Any) -> str | None:
    choices = _get(response, "choices") or []
    reason = _get(choices[0], "finish_reason") if choices else None
    return str(reason) if reason else None


def _extract_text(response: Any) -> str:
    choices = _get(response, "choices") or []
    if not choices:
        return ""
    message = _get(choices[0], "message")
    content = _get(message, "content")
    return content if isinstance(content, str) else ""


def _cost(response: Any) -> float:
    hidden = _get(response, "_hidden_params") or {}
    cost = _get(hidden, "response_cost")
    if isinstance(cost, int | float):
        return float(cost)
    try:
        import litellm

        return float(litellm.completion_cost(completion_response=response) or 0.0)
    except Exception:  # unknown pricing (local models, brand-new models)
        return 0.0


_NON_RETRYABLE_NAMES = {
    "AuthenticationError",
    "PermissionDeniedError",
    "NotFoundError",
    "BadRequestError",
    "ContextWindowExceededError",
    "ContentPolicyViolationError",
    "UnsupportedParamsError",
}


def _is_retryable(exc: Exception) -> bool:
    return type(exc).__name__ not in _NON_RETRYABLE_NAMES
