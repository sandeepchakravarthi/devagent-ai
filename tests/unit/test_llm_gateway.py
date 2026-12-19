from __future__ import annotations

from types import SimpleNamespace

import pytest
from devagent.core.exceptions import LLMError, ModelNotAllowedError, TokenBudgetExceeded
from devagent.llm.gateway import LLMGateway, ModelSelection, TokenBudget, validate_selection


def response(
    text: str = "ok", prompt: int = 10, completion: int = 5, finish: str = "stop"
) -> SimpleNamespace:
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=text), finish_reason=finish)],
        usage=SimpleNamespace(prompt_tokens=prompt, completion_tokens=completion),
        _hidden_params={"response_cost": 0.002},
    )


class Recorder:
    def __init__(self) -> None:
        self.records: list[dict] = []

    async def record(self, **kwargs):
        self.records.append(kwargs)


async def no_sleep(_: float) -> None:
    return None


def test_model_chain_precedence(make_settings):
    settings = make_settings(
        llm={
            "agents": {
                "planner": {
                    "model": "ollama-llama",
                    "fallback_models": ["openai-luna", "ollama-llama"],
                    "temperature": 0.2,
                    "max_tokens": 100,
                }
            }
        }
    )
    gw = LLMGateway(settings)
    assert gw.model_chain("planner") == ["ollama-llama", "openai-luna"]
    assert gw.model_chain("developer") == ["ollama-qwen-coder"]
    sel = ModelSelection(default_model="gemini-flash", agents={"planner": "groq-gpt-oss"})
    assert gw.model_chain("planner", sel) == ["groq-gpt-oss", "openai-luna", "ollama-llama"]
    assert gw.model_chain("developer", sel) == ["gemini-flash"]


@pytest.mark.parametrize(
    ("key", "expected"),
    [
        ("ollama-qwen-coder", "ollama_chat/qwen2.5-coder:7b"),
        ("openai-luna", "openai/gpt-6-luna"),
        ("anthropic-sonnet", "anthropic/claude-sonnet-5-5"),
        ("gemini-flash", "gemini/gemini-3.5-flash"),
        ("groq-gpt-oss", "groq/openai/gpt-oss-120b"),
        ("lmstudio-local", "openai/local-model"),
    ],
)
def test_litellm_model_strings(settings, monkeypatch, key, expected):
    for env in ("ANTHROPIC_API_KEY", "GEMINI_API_KEY", "GROQ_API_KEY"):
        monkeypatch.setenv(env, "k")
    kwargs = LLMGateway(settings).litellm_kwargs(key)
    assert kwargs["model"] == expected
    if key.startswith("ollama"):
        assert kwargs["api_base"] == "http://localhost:11434" and "api_key" not in kwargs
    if key == "lmstudio-local":
        assert kwargs["api_key"] == "not-needed"


async def test_complete_records_usage_and_budget(settings):
    calls = []

    async def fake(**kwargs):
        calls.append(kwargs)
        return response("hello")

    recorder = Recorder()
    gw = LLMGateway(settings, completion_fn=fake, recorder=recorder)
    budget = TokenBudget(limit=1000)
    result = await gw.complete(
        agent="planner", messages=[{"role": "user", "content": "x"}], task_id="t1", budget=budget
    )
    assert result.text == "hello"
    assert result.usage.total_tokens == 15 and result.usage.cost_usd == 0.002
    assert budget.used == 15 and budget.by_agent == {"planner": 15}
    assert calls[0]["temperature"] == 0.2 and calls[0]["max_tokens"] == 2048
    assert recorder.records[0]["success"] is True


async def test_falls_back_when_key_missing_and_on_errors(make_settings, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    settings = make_settings(
        llm={
            "agents": {
                "reviewer": {
                    "model": "openai-luna",
                    "fallback_models": ["ollama-llama"],
                    "temperature": 0,
                    "max_tokens": 100,
                }
            }
        }
    )
    used = []

    async def fake(**kwargs):
        used.append(kwargs["model"])
        return response()

    gw = LLMGateway(settings, completion_fn=fake)
    await gw.complete(agent="reviewer", messages=[], task_id="t", budget=TokenBudget(limit=100))
    assert used == ["ollama_chat/llama3.1:8b"]  # skipped OpenAI: no key


async def test_retries_transient_errors_then_raises(make_settings):
    settings = make_settings(llm={"max_retries": 2})
    attempts = []

    class RateLimitError(Exception):
        pass

    async def fake(**kwargs):
        attempts.append(1)
        raise RateLimitError("slow down")

    recorder = Recorder()
    gw = LLMGateway(settings, completion_fn=fake, recorder=recorder, sleep=no_sleep)
    with pytest.raises(LLMError, match="All models failed"):
        await gw.complete(agent="planner", messages=[], task_id="t", budget=TokenBudget(limit=100))
    assert len(attempts) == 3
    assert all(r["success"] is False for r in recorder.records)


async def test_does_not_retry_auth_errors(settings):
    attempts = []

    class AuthenticationError(Exception):
        pass

    async def fake(**kwargs):
        attempts.append(1)
        raise AuthenticationError("bad key")

    gw = LLMGateway(settings, completion_fn=fake, sleep=no_sleep)
    with pytest.raises(LLMError):
        await gw.complete(agent="planner", messages=[], task_id="t", budget=TokenBudget(limit=100))
    assert len(attempts) == 1


async def test_empty_response_is_an_error(make_settings):
    settings = make_settings(llm={"max_retries": 0})

    async def fake(**kwargs):
        return response("   ")

    gw = LLMGateway(settings, completion_fn=fake)
    with pytest.raises(LLMError, match="empty"):
        await gw.complete(agent="planner", messages=[], task_id="t", budget=TokenBudget(limit=100))


async def test_budget_exhausted_before_call(settings):
    gw = LLMGateway(settings, completion_fn=lambda **_: None)
    with pytest.raises(TokenBudgetExceeded):
        await gw.complete(
            agent="planner", messages=[], task_id="t", budget=TokenBudget(limit=10, used=10)
        )


def test_validate_selection(make_settings):
    settings = make_settings()
    ok = validate_selection(
        settings, ModelSelection(agents={"planner": "openai-luna"}), may_override=True
    )
    assert ok.agents == {"planner": "openai-luna"}
    assert validate_selection(settings, None, may_override=False).is_empty()
    with pytest.raises(ModelNotAllowedError, match="role"):
        validate_selection(
            settings, ModelSelection(default_model="openai-luna"), may_override=False
        )
    with pytest.raises(ModelNotAllowedError, match="Unknown agent"):
        validate_selection(
            settings, ModelSelection(agents={"hacker": "openai-luna"}), may_override=True
        )
    disabled = make_settings(llm={"allow_user_override": False})
    with pytest.raises(ModelNotAllowedError, match="disabled"):
        validate_selection(disabled, ModelSelection(default_model="openai-luna"), may_override=True)


async def test_extra_params_and_truncation(make_settings):
    settings = make_settings()
    calls = []

    async def fake(**kwargs):
        calls.append(kwargs)
        return response("partial", finish="length")

    gw = LLMGateway(settings, completion_fn=fake)
    result = await gw.complete(
        agent="developer", messages=[], task_id="t", budget=TokenBudget(limit=100)
    )
    assert result.truncated is True
    assert calls[0]["num_ctx"] == 16384 and calls[0]["repeat_penalty"] == 1.1


def test_extra_params_cannot_override_reserved_keys(make_settings):
    from devagent.core.exceptions import ConfigError

    with pytest.raises(ConfigError, match="extra_params"):
        make_settings(llm={"models": {"ollama-llama": {"extra_params": {"api_key": "x"}}}})
