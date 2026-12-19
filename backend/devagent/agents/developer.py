"""Developer agent: writes the code and the tests."""

from __future__ import annotations

from devagent.agents.base import BaseAgent, RunScope, render_files, to_json
from devagent.core.exceptions import LLMOutputParseError
from devagent.llm.parsing import parse_deletions, parse_file_blocks
from devagent.tools.file_tools import validate_generated_files
from devagent.tools.reports import is_test_path
from devagent.workflows.guards import ChangeResult, apply_changes


class DeveloperAgent(BaseAgent):
    name = "developer"

    def _system(self) -> str:
        return self.ctx.prompts.render(
            "developer_system",
            allowed_packages=", ".join(self.settings.sandbox.allowed_packages),
        )

    async def _generate(
        self, scope: RunScope, user: str, *, required_tests: bool = False
    ) -> tuple[dict[str, str], list[str]]:
        """Ask for file blocks, retrying when the answer is malformed or cut off."""
        system = self._system()
        base_user = user
        patterns = self.settings.workflow.test_file_patterns
        attempts = self.settings.llm.max_parse_retries + 1
        best: tuple[dict[str, str], list[str]] = ({}, [])
        problem = ""
        for attempt in range(1, attempts + 1):
            result = await self.ask(scope, system, user)
            blocks = parse_file_blocks(result.text, allow_unterminated=not result.truncated)
            files, errors = validate_generated_files(self.settings, blocks)
            if errors:
                await self.emit(
                    scope, "warning", "Some generated files were rejected", {"errors": errors[:10]}
                )
            has_tests = any(is_test_path(p, patterns) for p in files)
            if files and not result.truncated and (has_tests or not required_tests):
                return files, parse_deletions(result.text)
            if len(files) > len(best[0]):
                best = (files, parse_deletions(result.text))
            problem, hint = self._retry_hint(result.truncated, bool(files))
            await self.emit(
                scope,
                "retry",
                f"Developer output rejected ({problem}); retrying ({attempt}/{attempts})",
            )
            user = f"{base_user}\n\nIMPORTANT: {hint}"
        if best[0] and not required_tests:
            return best
        raise LLMOutputParseError(f"Developer failed after {attempts} attempts: {problem}")

    @staticmethod
    def _retry_hint(truncated: bool, has_files: bool) -> tuple[str, str]:
        if truncated:
            return (
                "answer was cut off at the token limit",
                "Your previous answer was CUT OFF because it was too long, so it is incomplete. "
                "Write the complete project again but SHORTER: concise code, at most 8 focused "
                "test cases per module, no repeated or near-identical cases, no long comments.",
            )
        if not has_files:
            return (
                "no valid file blocks",
                "Your previous answer contained no valid file blocks. Output each file as:\n"
                "=== FILE: path ===\n<content>\n=== END FILE ===",
            )
        return (
            "no test files",
            "Your previous answer had no test files. Include pytest tests under tests/.",
        )

    async def write_initial(self, scope: RunScope, request: str, plan: dict) -> dict[str, str]:
        user = self.ctx.prompts.render("developer_user", request=request, plan=to_json(plan))
        files, _ = await self._generate(scope, user, required_tests=True)
        patterns = self.settings.workflow.test_file_patterns
        tests = [p for p in files if is_test_path(p, patterns)]
        if not tests:
            raise LLMOutputParseError(
                "The Developer did not write any test files under tests/; refusing to continue "
                "without tests."
            )
        await self.ctx.short_memory.append(
            scope.task_id, self.name, "assistant", f"Wrote {len(files)} files: {sorted(files)}"
        )
        await self.emit(
            scope,
            "code",
            f"Generated {len(files)} files ({len(tests)} test files)",
            {"files": sorted(files)},
        )
        return files

    async def revise(
        self,
        scope: RunScope,
        request: str,
        plan: dict,
        files: dict[str, str],
        locked: dict[str, str],
        review_feedback: str,
    ) -> ChangeResult:
        user = self.ctx.prompts.render(
            "developer_revise",
            request=request,
            plan=to_json(plan),
            files=render_files(files),
            review_feedback=review_feedback,
            locked_tests=", ".join(sorted(locked)) or "(none)",
        )
        changes, deletions = await self._generate(scope, user)
        result = apply_changes(
            files,
            changes,
            deletions,
            locked=locked,
            patterns=self.settings.workflow.test_file_patterns,
            allow_new_tests=True,
        )
        if result.rejected:
            await self.emit(
                scope,
                "guard",
                "Rejected changes to locked test files",
                {"rejected": result.rejected},
            )
        await self.ctx.short_memory.append(
            scope.task_id,
            self.name,
            "assistant",
            f"Revised after review; changed {result.applied}",
        )
        await self.emit(
            scope,
            "code",
            f"Revision changed {len(result.applied)} files",
            {"files": result.applied},
        )
        return result
