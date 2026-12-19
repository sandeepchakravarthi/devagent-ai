# Architecture

## Components

```mermaid
flowchart TB
    UI[React UI] -- REST + SSE --> API[FastAPI]
    API --> RUN[Task runner<br/>asyncio, bounded concurrency]
    RUN --> G[LangGraph orchestrator]
    G --> A1[Planner] & A2[Developer] & A3[Tester] & A4[Debugger] & A5[Reviewer] & A6[GitHub agent]
    A1 & A2 & A4 & A5 --> LLM[LLM gateway<br/>LiteLLM]
    LLM --> OL[(Ollama / local)]
    LLM --> CL[(OpenAI / Anthropic / Gemini / Groq)]
    A2 & A3 & A5 & A6 -- MCP --> MCP[MCP tool server]
    MCP --> FS[Workspace files]
    MCP --> SB[Docker sandbox]
    MCP --> GH[GitHub API]
    G -- checkpoints --> PG[(PostgreSQL)]
    API --> PG
    A4 -- short-term memory --> RD[(Redis)]
    A4 -- lessons --> PG
```

## Request lifecycle

1. `POST /tasks` validates the model selection against config and RBAC, stores the task and
   starts a run in the **task runner**. The HTTP call returns immediately.
2. The runner calls `graph.ainvoke(state, thread_id=task_id)`. Each node:
   - records a status change and timeline events (`task_events`);
   - calls its agent with a `RunScope` (task id, token budget, model selection);
   - returns a partial state update. Any `DevAgentError` becomes `state.error` and the graph
     routes to `finalize`, so a run can never hang in a running status.
3. **Approval gates** (`plan_gate`, `pr_gate`) call `interrupt()`. The checkpoint is written to
   PostgreSQL and the asyncio task ends, so a paused run uses no resources.
4. `POST /tasks/{id}/decision` claims the approval atomically
   (`UPDATE ... WHERE pending_approval = :stage`) and resumes the graph with
   `Command(resume=decision)`.
5. `finalize` decides the terminal status (`completed`, `failed`, `rejected`) from the state.

On startup, `TaskRunner.recover()` resumes interrupted in-flight runs from their last checkpoint
(PostgreSQL checkpointer) or marks them failed (in-memory checkpointer).

## Workflow graph

| Node | Next | Rule |
|---|---|---|
| planner | plan_gate | always (unless error) |
| plan_gate | developer / planner / finalize | approve / revise (max `workflow.max_plan_revisions`) / reject |
| developer | tester | writes all files, locks tests |
| tester | reviewer / debugger / finalize | pass / fail with attempts left / fail with none left |
| debugger | tester | changes source files only |
| reviewer | pr_gate / revise | approved, or no review rounds left → pr_gate; blocking issues → revise |
| revise | tester | developer fixes review findings and may add new tests |
| pr_gate | github / revise / finalize | approve / request changes / reject |
| github | finalize | opens the PR, or skips it when no token is configured |

Recursion is bounded by `recursion_limit` (derived from the config limits) and by the token
budget (`workflow.max_total_tokens_per_task`).

## LLM gateway

`backend/devagent/llm/gateway.py` resolves a **model chain** for each call:

```
task override for the agent → task default → llm.agents.<agent>.model → llm.default_model
followed by llm.agents.<agent>.fallback_models
```

Each model is retried on transient errors (`llm.max_retries`, with backoff). Authentication and
bad-request errors are not retried. Usage (tokens, cost, latency) is recorded per call in
`llm_calls`. The gateway also reports truncation (`finish_reason == "length"`), and the
Developer then retries with stricter brevity instructions.

Agents ask for JSON only for small structured answers (plans, reviews), validated with Pydantic
and re-prompted on errors. Code uses a plain-text file-block format that small local models
follow far more reliably than JSON-escaped code.

## Tools over MCP

`backend/devagent/tools/mcp_server.py` registers the tools on an MCP server:
`list_workspace_files`, `read_workspace_file`, `write_workspace_files`, `run_tests`,
`run_static_analysis`, `github_status` and `create_pull_request`. With
`tools.transport: "mcp"` the agents call them through an MCP client (in-memory transport).
`devagent-mcp` serves the same tools over stdio to external MCP clients. Expected errors (unsafe
paths, sandbox failures) are returned as MCP tool errors with readable messages.

## Memory

- **Short-term (Redis):** a bounded, expiring list per task and agent. The Debugger reads it so
  it does not repeat fixes it already tried. It is cleared when the task ends.
- **Long-term (PostgreSQL `lessons`):** when debugging turns red tests green, the normalised
  failure signature and the fix summary are saved. Later debugging prompts include the most
  similar lessons (keyword overlap plus exception-type match).

## Data model

`users`, `tasks` (status, plan, files, test report, review, PR, token totals), `task_events`
(timeline), `llm_calls` (usage per call), `lessons` (long-term memory), plus LangGraph's
checkpoint tables. Schema changes go through Alembic (`backend/devagent/db/migrations`).
