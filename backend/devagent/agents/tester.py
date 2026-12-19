"""Testing agent: runs the test-suite in the Docker sandbox via the tools.

Deterministic on purpose: running pytest needs no LLM.
"""

from __future__ import annotations

from devagent.agents.base import BaseAgent, RunScope
from devagent.tools.reports import TestReport
from devagent.workflows.guards import verify_lock


class TesterAgent(BaseAgent):
    name = "tester"

    async def run(
        self, scope: RunScope, files: dict[str, str], locked: dict[str, str]
    ) -> TestReport:
        violations = verify_lock(files, locked)
        if violations:
            report = TestReport(
                passed=False,
                exit_code=-1,
                notes=["Locked test files were changed; refusing to run: " + ", ".join(violations)],
            )
            await self.emit(
                scope, "guard", "Test integrity check failed", {"violations": violations}
            )
            return report
        await self.ctx.tools.write_files(scope.task_id, files)
        report = await self.ctx.tools.run_tests(scope.task_id)
        await self.emit(
            scope,
            "tests",
            report.summary(),
            {
                "passed": report.passed,
                "total": report.total,
                "failed": report.failed_count + report.error_count,
                "coverage": report.coverage_percent,
                "duration": report.duration_seconds,
            },
        )
        return report
