"""Planner agent: turns a request into a reviewed, testable plan."""

from __future__ import annotations

from devagent.agents.base import BaseAgent, RunScope, to_json
from devagent.workflows.state import Plan


class PlannerAgent(BaseAgent):
    name = "planner"

    async def run(
        self,
        scope: RunScope,
        request: str,
        *,
        feedback: str = "",
        previous_plan: dict | None = None,
    ) -> Plan:
        system = self.ctx.prompts.render(
            "planner_system",
            allowed_packages=", ".join(self.settings.sandbox.allowed_packages),
            max_files=self.settings.workflow.max_files_per_task,
        )
        feedback_section = ""
        if feedback:
            feedback_section = (
                "\nA human reviewer asked for changes to the previous plan.\n"
                f"Previous plan:\n{to_json(previous_plan or {})}\n"
                f"Reviewer feedback:\n{feedback}\nProduce an updated plan.\n"
            )
        user = self.ctx.prompts.render(
            "planner_user", request=request, feedback_section=feedback_section
        )
        plan = await self.ask_json(scope, system, user, Plan)
        if not plan.files:
            plan.steps.insert(0, "Decide the file layout (the model did not list files).")
        await self.emit(
            scope,
            "plan",
            f"Plan ready: {plan.summary}",
            {"files": [f.path for f in plan.files], "steps": len(plan.steps)},
        )
        return plan
