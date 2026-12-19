"""Orchestrator: the LangGraph state machine that coordinates the agents.

::

    planner -> plan_gate --approve--> developer -> tester --pass--> reviewer
       ^          |revise                            |fail            |
       +----------+                                  v                v
                  |reject                        debugger      review_next?
                  v                         (max N attempts)   /          \\
              finalize <--- tests still failing ---+       revise       pr_gate
                  ^                                    (-> tester)    /   |    \\
                  +------------------ reject --------------------------+ revise approve
                  +------------------------------------------- github <--------+

``plan_gate`` and ``pr_gate`` pause the graph with ``interrupt()`` until a
human decides in the UI; the checkpointer persists the paused run.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import Any

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from devagent.agents.base import AgentContext, RunScope
from devagent.agents.debugger import DebuggerAgent, failure_text
from devagent.agents.developer import DeveloperAgent
from devagent.agents.github_agent import GitHubAgent
from devagent.agents.planner import PlannerAgent
from devagent.agents.reviewer import ReviewerAgent, review_feedback
from devagent.agents.tester import TesterAgent
from devagent.core.exceptions import DevAgentError, LLMOutputParseError
from devagent.core.telemetry import get_tracer
from devagent.db.models import TaskStatus
from devagent.llm.gateway import ModelSelection, TokenBudget
from devagent.tools.reports import TestReport
from devagent.workflows.guards import lock_tests
from devagent.workflows.state import HumanDecision, Plan, Review, WorkflowState

logger = logging.getLogger(__name__)
NodeFn = Callable[[WorkflowState, RunScope], Awaitable[dict[str, Any]]]


class WorkflowDeps:
    """Agents built from one shared :class:`AgentContext`."""

    def __init__(self, ctx: AgentContext) -> None:
        self.ctx = ctx
        self.planner = PlannerAgent(ctx)
        self.developer = DeveloperAgent(ctx)
        self.tester = TesterAgent(ctx)
        self.debugger = DebuggerAgent(ctx)
        self.reviewer = ReviewerAgent(ctx)
        self.github = GitHubAgent(ctx)


def build_workflow(ctx: AgentContext) -> StateGraph:
    deps = WorkflowDeps(ctx)
    settings = ctx.settings
    wf = settings.workflow
    reporter = ctx.reporter
    tracer = get_tracer("devagent.workflow")

    def scope_for(state: WorkflowState) -> RunScope:
        return RunScope(
            task_id=state["task_id"],
            budget=TokenBudget(
                limit=wf.max_total_tokens_per_task, used=state.get("tokens_used", 0)
            ),
            selection=ModelSelection.model_validate(state.get("selection") or {}),
        )

    def node(name: str, fn: NodeFn) -> Any:
        """Wrap an agent step with tracing, token accounting and error capture."""

        async def run(state: WorkflowState) -> dict[str, Any]:
            scope = scope_for(state)
            with tracer.start_as_current_span(f"node.{name}") as span:
                span.set_attribute("task.id", scope.task_id)
                try:
                    update = await fn(state, scope)
                except DevAgentError as exc:
                    logger.warning("Node %s failed for task %s: %s", name, scope.task_id, exc)
                    await reporter.event(scope.task_id, name, "error", str(exc)[:2000])
                    update = {"error": f"{name}: {exc}"[:4000]}
                span.set_attribute("tokens.used_total", scope.budget.used)
            update["tokens_used"] = scope.budget.used
            return update

        run.__name__ = f"node_{name}"
        return run

    # ------------------------------------------------------------- nodes
    async def plan_node(state: WorkflowState, scope: RunScope) -> dict[str, Any]:
        await reporter.set_status(
            scope.task_id, TaskStatus.PLANNING, "planner", "Planning the task"
        )
        plan = await deps.planner.run(
            scope,
            state["request"],
            feedback=state.get("plan_feedback", ""),
            previous_plan=state.get("plan"),
        )
        await reporter.update(scope.task_id, plan=plan.model_dump())
        if wf.require_plan_approval:
            await reporter.update(
                scope.task_id, status=TaskStatus.AWAITING_PLAN_APPROVAL, pending_approval="plan"
            )
            await reporter.event(
                scope.task_id, "orchestrator", "approval", "Waiting for a human to approve the plan"
            )
        return {"plan": plan.model_dump(), "plan_feedback": ""}

    async def plan_gate(state: WorkflowState, scope: RunScope) -> dict[str, Any]:
        if not wf.require_plan_approval:
            return {"plan_decision": "approve"}
        decision = HumanDecision.model_validate(
            interrupt({"type": "plan_approval", "task_id": scope.task_id, "plan": state["plan"]})
        )
        await reporter.update(scope.task_id, pending_approval=None)
        await reporter.event(
            scope.task_id,
            "human",
            "decision",
            f"Plan {decision.decision}d by {decision.by or 'reviewer'}",
            {"decision": decision.decision, "feedback": decision.feedback},
        )
        if decision.decision == "revise":
            revisions = state.get("plan_revisions", 0) + 1
            if revisions > wf.max_plan_revisions:
                return {
                    "plan_decision": "reject",
                    "error": f"Plan revision limit ({wf.max_plan_revisions}) reached",
                }
            return {
                "plan_decision": "revise",
                "plan_feedback": decision.feedback,
                "plan_revisions": revisions,
            }
        return {"plan_decision": decision.decision}

    async def develop_node(state: WorkflowState, scope: RunScope) -> dict[str, Any]:
        await reporter.set_status(
            scope.task_id, TaskStatus.DEVELOPING, "developer", "Writing code and tests"
        )
        files = await deps.developer.write_initial(scope, state["request"], state["plan"])
        locked = lock_tests(files, wf.test_file_patterns) if wf.lock_tests_after_generation else {}
        if locked:
            await reporter.event(
                scope.task_id,
                "orchestrator",
                "guard",
                f"Locked {len(locked)} test files against modification",
                {"locked": sorted(locked)},
            )
        await reporter.update(scope.task_id, files=files)
        return {"files": files, "locked_tests": locked, "debug_attempts": 0, "last_failure": ""}

    async def revise_node(state: WorkflowState, scope: RunScope) -> dict[str, Any]:
        await reporter.set_status(
            scope.task_id, TaskStatus.DEVELOPING, "developer", "Revising code after review"
        )
        feedback = state.get("human_feedback") or review_feedback(
            Review.model_validate(state["review"])
        )
        locked = dict(state.get("locked_tests", {}))
        result = await deps.developer.revise(
            scope, state["request"], state["plan"], state["files"], locked, feedback
        )
        if wf.lock_tests_after_generation:
            for path, digest in lock_tests(result.files, wf.test_file_patterns).items():
                locked.setdefault(path, digest)
        await reporter.update(
            scope.task_id, files=result.files, review_rounds=state.get("review_rounds", 0) + 1
        )
        return {
            "files": result.files,
            "locked_tests": locked,
            "review_rounds": state.get("review_rounds", 0) + 1,
            "debug_attempts": 0,
            "human_feedback": "",
            "last_failure": "",
        }

    async def test_node(state: WorkflowState, scope: RunScope) -> dict[str, Any]:
        await reporter.set_status(
            scope.task_id, TaskStatus.TESTING, "tester", "Running tests in the Docker sandbox"
        )
        report = await deps.tester.run(scope, state["files"], state.get("locked_tests", {}))
        await reporter.update(scope.task_id, test_report=report.model_dump(), files=state["files"])
        update: dict[str, Any] = {"test_report": report.model_dump()}
        if report.passed:
            if state.get("last_failure") and state.get("debug_attempts", 0) > 0 and ctx.lessons:
                await ctx.lessons.remember(state["last_failure"], state.get("last_fix_summary", ""))
                await reporter.event(
                    scope.task_id,
                    "memory",
                    "lesson",
                    "Saved the successful fix to long-term memory",
                )
            update["last_failure"] = ""
        elif not state.get("last_failure"):
            update["last_failure"] = failure_text(report)
        return update

    async def debug_node(state: WorkflowState, scope: RunScope) -> dict[str, Any]:
        attempt = state.get("debug_attempts", 0) + 1
        await reporter.set_status(
            scope.task_id,
            TaskStatus.DEBUGGING,
            "debugger",
            f"Fixing failing tests (attempt {attempt}/{wf.max_debug_attempts})",
        )
        try:
            result, summary = await deps.debugger.run(
                scope,
                state["plan"],
                state["files"],
                TestReport.model_validate(state["test_report"]),
                state.get("locked_tests", {}),
                attempt,
            )
        except LLMOutputParseError as exc:
            # An unusable answer costs one attempt; it does not end the task.
            await reporter.event(
                scope.task_id, "debugger", "warning", f"Attempt {attempt} produced no fix: {exc}"
            )
            await ctx.short_memory.append(
                scope.task_id,
                "debugger",
                "assistant",
                f"Attempt {attempt}: produced no usable file changes (use the file block format)",
            )
            await reporter.update(scope.task_id, debug_attempts=attempt)
            return {"debug_attempts": attempt}
        await reporter.update(scope.task_id, files=result.files, debug_attempts=attempt)
        return {"files": result.files, "debug_attempts": attempt, "last_fix_summary": summary}

    async def review_node(state: WorkflowState, scope: RunScope) -> dict[str, Any]:
        await reporter.set_status(
            scope.task_id, TaskStatus.REVIEWING, "reviewer", "Reviewing quality and security"
        )
        review = await deps.reviewer.run(
            scope,
            state["request"],
            state["plan"],
            state["files"],
            TestReport.model_validate(state["test_report"]),
        )
        rounds = state.get("review_rounds", 0)
        next_step = "pr_gate" if review.approved or rounds >= wf.max_review_rounds else "revise"
        await reporter.update(scope.task_id, review=review.model_dump())
        if next_step == "pr_gate" and wf.require_pr_approval:
            await reporter.update(
                scope.task_id, status=TaskStatus.AWAITING_PR_APPROVAL, pending_approval="pr"
            )
            await reporter.event(
                scope.task_id,
                "orchestrator",
                "approval",
                "Waiting for a human to approve the pull request",
            )
        return {"review": review.model_dump(), "review_next": next_step}

    async def pr_gate(state: WorkflowState, scope: RunScope) -> dict[str, Any]:
        if not wf.require_pr_approval:
            return {"pr_decision": "approve", "approved_by": "auto"}
        decision = HumanDecision.model_validate(
            interrupt({"type": "pr_approval", "task_id": scope.task_id, "review": state["review"]})
        )
        await reporter.update(scope.task_id, pending_approval=None)
        await reporter.event(
            scope.task_id,
            "human",
            "decision",
            f"Pull request {decision.decision}d by {decision.by or 'reviewer'}",
            {"decision": decision.decision, "feedback": decision.feedback},
        )
        update: dict[str, Any] = {"pr_decision": decision.decision, "approved_by": decision.by}
        if decision.decision == "revise":
            update["human_feedback"] = decision.feedback or "Address the review findings."
        return update

    async def github_node(state: WorkflowState, scope: RunScope) -> dict[str, Any]:
        await reporter.set_status(
            scope.task_id, TaskStatus.CREATING_PR, "github", "Creating the pull request"
        )
        pr = await deps.github.run(
            scope,
            title=state["title"],
            request=state["request"],
            plan=Plan.model_validate(state["plan"]),
            files=state["files"],
            report=TestReport.model_validate(state["test_report"]),
            review=Review.model_validate(state["review"]),
            approved_by=state.get("approved_by", ""),
        )
        if not pr.get("skipped"):
            await reporter.update(
                scope.task_id, pr_url=pr["url"], pr_number=pr["number"], branch=pr["branch"]
            )
        return {"pr": pr}

    async def finalize(state: WorkflowState, scope: RunScope) -> dict[str, Any]:
        status, message, error = final_outcome(state, wf.max_debug_attempts)
        await reporter.update(scope.task_id, status=status, error=error)
        await reporter.event(
            scope.task_id, "orchestrator", "status", message, {"status": status.value}
        )
        await ctx.short_memory.clear(scope.task_id)
        return {"status": status.value}

    # ------------------------------------------------------------- routes
    def after_plan_gate(state: WorkflowState) -> str:
        if state.get("error"):
            return "finalize"
        return {"approve": "developer", "revise": "planner"}.get(
            state.get("plan_decision", ""), "finalize"
        )

    def after_tests(state: WorkflowState) -> str:
        if state.get("error"):
            return "finalize"
        if state["test_report"]["passed"]:
            return "reviewer"
        if state.get("debug_attempts", 0) < wf.max_debug_attempts:
            return "debugger"
        return "finalize"

    def after_review(state: WorkflowState) -> str:
        if state.get("error"):
            return "finalize"
        return str(state.get("review_next", "pr_gate"))

    def after_pr_gate(state: WorkflowState) -> str:
        if state.get("error"):
            return "finalize"
        return {"approve": "github", "revise": "revise"}.get(
            state.get("pr_decision", ""), "finalize"
        )

    def ok_or_finalize(target: str) -> Callable[[WorkflowState], str]:
        def route(state: WorkflowState) -> str:
            return "finalize" if state.get("error") else target

        return route

    graph = StateGraph(WorkflowState)
    graph.add_node("planner", node("planner", plan_node))
    graph.add_node("plan_gate", node("plan_gate", plan_gate))
    graph.add_node("developer", node("developer", develop_node))
    graph.add_node("revise", node("revise", revise_node))
    graph.add_node("tester", node("tester", test_node))
    graph.add_node("debugger", node("debugger", debug_node))
    graph.add_node("reviewer", node("reviewer", review_node))
    graph.add_node("pr_gate", node("pr_gate", pr_gate))
    graph.add_node("github", node("github", github_node))
    graph.add_node("finalize", node("finalize", finalize))

    graph.add_edge(START, "planner")
    graph.add_conditional_edges("planner", ok_or_finalize("plan_gate"), ["plan_gate", "finalize"])
    graph.add_conditional_edges("plan_gate", after_plan_gate, ["developer", "planner", "finalize"])
    graph.add_conditional_edges("developer", ok_or_finalize("tester"), ["tester", "finalize"])
    graph.add_conditional_edges("revise", ok_or_finalize("tester"), ["tester", "finalize"])
    graph.add_conditional_edges("tester", after_tests, ["reviewer", "debugger", "finalize"])
    graph.add_conditional_edges("debugger", ok_or_finalize("tester"), ["tester", "finalize"])
    graph.add_conditional_edges("reviewer", after_review, ["pr_gate", "revise", "finalize"])
    graph.add_conditional_edges("pr_gate", after_pr_gate, ["github", "revise", "finalize"])
    graph.add_edge("github", "finalize")
    graph.add_edge("finalize", END)
    return graph


def final_outcome(
    state: WorkflowState, max_debug_attempts: int
) -> tuple[TaskStatus, str, str | None]:
    """Decide the terminal status from the final workflow state."""
    pr = state.get("pr")
    if pr and not state.get("error"):
        if pr.get("skipped"):
            return (
                TaskStatus.COMPLETED,
                "Completed. No pull request was opened (GitHub is not configured).",
                None,
            )
        return TaskStatus.COMPLETED, f"Completed. Pull request: {pr.get('url')}", None
    if state.get("plan_decision") == "reject" or state.get("pr_decision") == "reject":
        reason = state.get("error") or "Rejected by a human reviewer"
        return TaskStatus.REJECTED, reason, reason
    if state.get("error"):
        return TaskStatus.FAILED, f"Failed: {state['error']}", state["error"]
    report = state.get("test_report")
    if report and not report.get("passed"):
        reason = f"Tests still failing after {max_debug_attempts} debugging attempts"
        return TaskStatus.FAILED, reason, reason
    return TaskStatus.FAILED, "Workflow ended unexpectedly", "Workflow ended unexpectedly"
