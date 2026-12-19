"""Debugging agent: fixes application code until the locked tests pass."""

from __future__ import annotations

import re

from devagent.agents.base import BaseAgent, RunScope, render_files
from devagent.core.exceptions import LLMOutputParseError
from devagent.llm.parsing import parse_deletions, parse_file_blocks
from devagent.tools.file_tools import validate_generated_files
from devagent.tools.reports import TestReport, is_test_path, truncate
from devagent.workflows.guards import ChangeResult, apply_changes

_SUMMARY_RE = re.compile(r"^\s*FIX SUMMARY:\s*(.+)$", re.MULTILINE | re.IGNORECASE)


def failure_text(report: TestReport) -> str:
    """A compact description of what failed, used for prompts and memory."""
    if report.failures:
        return "\n".join(f"- {f.test}: {f.message}" for f in report.failures[:15])
    lines = [line for line in report.output.splitlines() if "Error" in line or "error" in line]
    notes = "\n".join(report.notes)
    return (notes + "\n" + "\n".join(lines[-15:])).strip() or report.summary()


class DebuggerAgent(BaseAgent):
    name = "debugger"

    async def run(
        self,
        scope: RunScope,
        plan: dict,
        files: dict[str, str],
        report: TestReport,
        locked: dict[str, str],
        attempt: int,
    ) -> tuple[ChangeResult, str]:
        patterns = self.settings.workflow.test_file_patterns
        tests = {p: c for p, c in files.items() if is_test_path(p, patterns)}
        sources = {p: c for p, c in files.items() if p not in tests}
        failures = failure_text(report)

        history = await self.ctx.short_memory.history(scope.task_id, self.name, limit=6)
        history_section = ""
        if history:
            tried = "\n".join(f"- {h['content']}" for h in history)
            history_section = f"\nFixes already tried on this task (do not repeat them):\n{tried}\n"

        lessons_section = ""
        if self.ctx.lessons and self.settings.memory.long_term_enabled:
            lessons = await self.ctx.lessons.recall(
                failures, self.settings.memory.max_lessons_in_prompt
            )
            if lessons:
                lessons_section = (
                    "\nLessons from similar past failures:\n"
                    + "\n".join(f"- {lesson.fix_summary}" for lesson in lessons)
                    + "\n"
                )

        system = self.ctx.prompts.render(
            "debugger_system",
            allowed_packages=", ".join(self.settings.sandbox.allowed_packages),
        )
        user = self.ctx.prompts.render(
            "debugger_user",
            plan_summary=plan.get("summary", ""),
            test_summary=report.summary(),
            failures=failures,
            output=truncate(report.output, 6000),
            test_files=render_files(tests, 25_000),
            source_files=render_files(sources, 40_000),
            history_section=history_section,
            lessons_section=lessons_section,
        )
        answer = await self.ask(scope, system, user)
        text = answer.text
        blocks = parse_file_blocks(text, allow_unterminated=not answer.truncated)
        changes, errors = validate_generated_files(self.settings, blocks)
        if errors:
            await self.emit(
                scope, "warning", "Some debugger files were rejected", {"errors": errors[:10]}
            )
        if not changes:
            raise LLMOutputParseError("The Debugging agent returned no file changes")
        summary_match = _SUMMARY_RE.search(text)
        summary = (
            summary_match.group(1).strip() if summary_match else f"Changed {sorted(changes)}"
        )[:500]

        result = apply_changes(
            files,
            changes,
            parse_deletions(text),
            locked=locked,
            patterns=patterns,
            allow_new_tests=False,
        )
        if result.rejected:
            await self.emit(
                scope,
                "guard",
                "Blocked an attempt to edit locked test files; only source changes were applied",
                {"rejected": result.rejected},
            )
        await self.ctx.short_memory.append(
            scope.task_id, self.name, "assistant", f"Attempt {attempt}: {summary}"
        )
        await self.emit(scope, "debug", f"Attempt {attempt}: {summary}", {"files": result.applied})
        return result, summary
