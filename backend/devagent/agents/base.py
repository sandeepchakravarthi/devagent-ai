"""Shared agent infrastructure."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path
from string import Template
from typing import Any, TypeVar

from pydantic import BaseModel, ValidationError

from devagent.core.config import Settings
from devagent.core.exceptions import ConfigError, LLMOutputParseError
from devagent.llm.gateway import LLMGateway, LLMResult, ModelSelection, TokenBudget
from devagent.llm.parsing import json_candidates
from devagent.memory.long_term import LessonStore
from devagent.memory.short_term import ShortTermMemory
from devagent.services.reporter import TaskReporter
from devagent.tools.client import ToolClient

logger = logging.getLogger(__name__)
ModelT = TypeVar("ModelT", bound=BaseModel)


class PromptLibrary:
    """Loads ``$variable`` templates from ``paths.prompts_dir``."""

    def __init__(self, prompts_dir: Path) -> None:
        self._dir = prompts_dir
        self._cache: dict[str, Template] = {}

    def render(self, name: str, **values: Any) -> str:
        if name not in self._cache:
            path = self._dir / f"{name}.md"
            if not path.is_file():
                raise ConfigError(f"Prompt template not found: {path}")
            self._cache[name] = Template(path.read_text(encoding="utf-8"))
        try:
            return self._cache[name].substitute({k: str(v) for k, v in values.items()})
        except KeyError as exc:
            raise ConfigError(f"Prompt '{name}' needs a value for {exc}") from exc


@dataclass
class AgentContext:
    settings: Settings
    llm: LLMGateway
    tools: ToolClient
    reporter: TaskReporter
    short_memory: ShortTermMemory
    lessons: LessonStore | None
    prompts: PromptLibrary


@dataclass
class RunScope:
    """Everything one agent call needs to know about the current task."""

    task_id: str
    budget: TokenBudget
    selection: ModelSelection


class BaseAgent:
    name: str = "agent"

    def __init__(self, ctx: AgentContext) -> None:
        self.ctx = ctx
        self.settings = ctx.settings

    async def emit(
        self, scope: RunScope, kind: str, message: str, data: dict[str, Any] | None = None
    ) -> None:
        await self.ctx.reporter.event(scope.task_id, self.name, kind, message, data)

    async def ask(self, scope: RunScope, system: str, user: str) -> LLMResult:
        return await self.ctx.llm.complete(
            agent=self.name,
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
            task_id=scope.task_id,
            budget=scope.budget,
            selection=scope.selection,
        )

    async def ask_text(self, scope: RunScope, system: str, user: str) -> str:
        return (await self.ask(scope, system, user)).text

    async def ask_json(
        self, scope: RunScope, system: str, user: str, model: type[ModelT]
    ) -> ModelT:
        """Ask for JSON and validate it, re-prompting on malformed output.

        Every JSON object in the answer is tried against the schema, so a
        malformed outer object does not make a nested one count as the answer.
        """
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        last_error = ""
        for attempt in range(self.settings.llm.max_parse_retries + 1):
            result = await self.ctx.llm.complete(
                agent=self.name,
                messages=messages,
                task_id=scope.task_id,
                budget=scope.budget,
                selection=scope.selection,
            )
            candidates = json_candidates(result.text)
            last_error = "No JSON object found in the answer"
            for candidate in candidates:
                try:
                    return model.model_validate(candidate)
                except ValidationError as exc:
                    last_error = str(exc)[:800]
            logger.info("%s: invalid JSON on attempt %d: %s", self.name, attempt + 1, last_error)
            messages += [
                {"role": "assistant", "content": result.text[:4000]},
                {
                    "role": "user",
                    "content": "Your answer was not valid. Error:\n"
                    f"{last_error}\n"
                    "Reply again with ONLY the JSON object in the required shape.",
                },
            ]
        raise LLMOutputParseError(f"{self.name} did not return valid JSON: {last_error}")


def render_files(files: dict[str, str], limit_chars: int = 60_000) -> str:
    """Format files for a prompt, truncating very large projects."""
    parts: list[str] = []
    used = 0
    for path, content in sorted(files.items()):
        block = f"=== FILE: {path} ===\n{content.rstrip()}\n=== END FILE ==="
        if used + len(block) > limit_chars:
            parts.append(f"(... {len(files) - len(parts)} more files omitted ...)")
            break
        parts.append(block)
        used += len(block)
    return "\n\n".join(parts) if parts else "(none)"


def to_json(data: Any) -> str:
    return json.dumps(data, indent=2, ensure_ascii=False)
