"""Review agent: deterministic security tooling plus an LLM code review.

Static tools (bandit, ruff, secret scan) run first in the sandbox; the LLM
then reviews with those findings in view. Whether the review blocks is
decided by rule (``review.block_on_severity``), not by the model.
"""

from __future__ import annotations

from devagent.agents.base import BaseAgent, RunScope, render_files
from devagent.core.config import SEVERITY_ORDER
from devagent.core.exceptions import LLMError, LLMOutputParseError
from devagent.tools.reports import StaticAnalysisReport, TestReport
from devagent.workflows.state import LLMReview, Review, ReviewIssue


class ReviewerAgent(BaseAgent):
    name = "reviewer"

    async def run(
        self,
        scope: RunScope,
        request: str,
        plan: dict,
        files: dict[str, str],
        report: TestReport,
    ) -> Review:
        cfg = self.settings.review
        await self.ctx.tools.write_files(scope.task_id, files)
        static: StaticAnalysisReport = await self.ctx.tools.run_static_analysis(scope.task_id)
        issues = [
            ReviewIssue(
                severity=i.severity,
                message=f"[{i.code}] {i.message}" if i.code else i.message,
                file=i.file,
                line=i.line,
                source=i.source,
            )
            for i in static.issues
        ]
        if not report.passed:
            issues.append(
                ReviewIssue(
                    severity="high",
                    source="tests",
                    message=f"Tests are not passing: {report.summary()}",
                )
            )
        coverage = report.coverage_percent
        if coverage is not None and coverage < cfg.min_coverage_percent:
            issues.append(
                ReviewIssue(
                    severity=cfg.coverage_issue_severity,
                    source="coverage",
                    message=f"Test coverage {coverage:.1f}% is below the required "
                    f"{cfg.min_coverage_percent:.0f}%. Add tests for uncovered code.",
                )
            )

        summary = "Automated checks completed."
        score: float | None = None
        if cfg.llm_review:
            findings = (
                "\n".join(
                    f"- [{i.severity}] {i.source} {i.file or ''}:{i.line or ''} {i.message}"
                    for i in issues
                )
                or "(none)"
            )
            system = self.ctx.prompts.render("reviewer_system")
            user = self.ctx.prompts.render(
                "reviewer_user",
                request=request,
                plan_summary=plan.get("summary", ""),
                test_summary=report.summary(),
                static_findings=findings,
                files=render_files(files, 60_000),
            )
            try:
                llm_review = await self.ask_json(scope, system, user, LLMReview)
                summary = llm_review.summary or summary
                score = llm_review.score
                issues.extend(i.model_copy(update={"source": "llm"}) for i in llm_review.issues)
            except (LLMError, LLMOutputParseError) as exc:
                # The deterministic checks still stand; a human sees the PR anyway.
                await self.emit(scope, "warning", f"LLM review unavailable: {exc}")

        threshold = SEVERITY_ORDER[cfg.block_on_severity]
        blocking = [i for i in issues if SEVERITY_ORDER[i.severity] >= threshold]
        review = Review(
            approved=not blocking,
            summary=summary,
            score=score,
            issues=issues,
            blocking_issues=blocking,
            tools_run=static.tools_run,
        )
        verdict = "approved" if review.approved else f"{len(blocking)} blocking issue(s)"
        await self.emit(
            scope,
            "review",
            f"Review {verdict}; {len(issues)} findings in total",
            {"approved": review.approved, "blocking": len(blocking), "score": score},
        )
        return review


def review_feedback(review: Review) -> str:
    issues = review.blocking_issues or review.issues
    return (
        "\n".join(f"- [{i.severity}] {_location(i.file, i.line)}: {i.message}" for i in issues[:30])
        or review.summary
    )


def _location(file: str | None, line: int | None) -> str:
    return f"{file or 'project'}{f':{line}' if line else ''}"
