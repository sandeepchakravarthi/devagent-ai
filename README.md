# DevAgent AI — Autonomous Multi-Agent Software Engineering Platform

[![CI](https://github.com/sandeepchakravarthi/devagent-ai/actions/workflows/ci.yml/badge.svg)](https://github.com/sandeepchakravarthi/devagent-ai/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.11%2B-blue)
![LangGraph](https://img.shields.io/badge/orchestration-LangGraph-6f42c1)
![License](https://img.shields.io/badge/license-MIT-green)

Give DevAgent AI a software task such as:

> *Create a FastAPI login API with JWT authentication and unit tests.*

A team of AI agents then **plans** the work, **writes** the code and tests, **runs** them in an
isolated Docker sandbox, **debugs** failures, **reviews** quality and security, and opens a
**GitHub pull request**. A human approves the plan and the pull request.

It runs on **local models** (Ollama — private and free) or **cloud models** (OpenAI, Anthropic,
Gemini, Groq, any OpenAI-compatible server). You switch models in a JSON config file, or per task
in the UI.

<p align="center">
  <img src="docs/images/task-timeline.png" alt="Live agent timeline for a task" width="90%">
</p>

---

## Contents

- [How it works](#how-it-works)
- [Features](#features)
- [Tech stack](#tech-stack)
- [Quick start (local models)](#quick-start-local-models)
- [Configuration](#configuration)
- [Using cloud models](#using-cloud-models)
- [GitHub pull requests](#github-pull-requests)
- [Security model](#security-model)
- [Testing](#testing)
- [Running everything in Docker](#running-everything-in-docker)
- [Project structure](#project-structure)
- [API overview](#api-overview)
- [Limitations and roadmap](#limitations-and-roadmap)

## How it works

```mermaid
flowchart LR
    U([User request]) --> P[Planner agent]
    P --> HP{{Human: approve plan?}}
    HP -- revise --> P
    HP -- approve --> D[Developer agent]
    D --> T[Testing agent<br/>pytest in Docker sandbox]
    T -- fail --> DB[Debugging agent]
    DB --> T
    T -- pass --> R[Review agent<br/>bandit + ruff + secret scan + LLM]
    R -- blocking issues --> DV[Developer revises]
    DV --> T
    R -- ok --> HR{{Human: approve PR?}}
    HR -- approve --> G[GitHub agent<br/>branch + commit + PR]
    HR -- request changes --> DV
    HP -- reject --> X([Rejected])
    HR -- reject --> X
    G --> Done([Pull request ready for review])
```

The **orchestrator** is a LangGraph state machine. Each agent is a node; routing, retry limits
and human approval gates are edges. When a human must decide, the graph pauses with
`interrupt()`. Its state is saved in PostgreSQL, so the run survives a server restart and resumes
when someone approves in the UI.

| Agent | Uses an LLM? | Job |
|---|---|---|
| Planner | yes | Turns the request into a plan: files, steps, test strategy, risks |
| Developer | yes | Writes complete code **and** pytest tests; revises after review feedback |
| Testing | no | Runs pytest with coverage in a locked-down Docker container |
| Debugging | yes | Fixes the *application code* until the locked tests pass |
| Review | yes + tools | bandit, ruff and a secret scan, then an LLM review; blocking decided by rule |
| GitHub | no | One commit on a new branch plus a draft pull request with a full report |

### Screenshots

| New task with local/cloud model choice | Security and quality review |
|---|---|
| ![New task](docs/images/new-task.png) | ![Review](docs/images/task-review.png) |

The screenshots show a real run with `qwen2.5-coder:1.5b` on Ollama: planned, coded, tested in
the sandbox and reviewed in under two minutes on a 2-CPU machine, at $0 cost.

## Features

- **Multi-agent orchestration with LangGraph**: conditional routing, loops and checkpoints.
- **Local or cloud LLMs through one wrapper** (LiteLLM): Ollama, OpenAI, Anthropic, Gemini,
  Groq, LM Studio or vLLM. Each agent can use a different model, with automatic fallbacks.
- **Per-task model choice** in the UI (for roles that have the `model:override` permission).
- **Everything configurable in JSON**: `config/config.dev.json` and `config/config.prod.json`.
  Only secrets live in `.env`.
- **MCP tools**: file operations, test execution, static analysis and GitHub are exposed by an
  MCP server. The agents call them over MCP, and so can any MCP client (Claude Desktop, Cursor).
- **Docker sandbox**: no network, non-root, read-only root filesystem, no capabilities,
  CPU/memory/PID/time limits, optional gVisor.
- **Test-integrity guard**: tests are hash-locked after generation, so the debugger cannot "fix"
  a failure by weakening a test.
- **Automatic retry and debugging loops** with hard limits on attempts and tokens per task.
- **Human-in-the-loop**: approve, request changes or reject at both the plan and PR stages.
- **Memory**: short-term per-task agent memory in Redis, and long-term "lessons" in PostgreSQL
  (how past failures were fixed, recalled for similar errors).
- **Monitoring**: per-call token usage, cost and latency; a metrics dashboard; OpenTelemetry
  traces; optional LangSmith.
- **Auth and RBAC**: JWT login, bcrypt passwords, and roles `admin`, `reviewer`, `developer`,
  `viewer`, defined in config.
- **React + TypeScript UI** with a live agent timeline (server-sent events), approvals, a code
  viewer, test and review reports, and a zip download.

## Tech stack

| Layer | Technology |
|---|---|
| Backend | Python 3.11+, FastAPI, Pydantic v2 |
| Agent orchestration | LangGraph (Postgres checkpointer) |
| LLM | LiteLLM → Ollama / OpenAI / Anthropic / Gemini / Groq / OpenAI-compatible |
| Tool integration | MCP (Model Context Protocol) server and client |
| Version control | GitHub REST API (Git Data API) |
| Code execution | Docker sandbox (docker SDK) |
| Testing | pytest, pytest-cov, bandit, ruff |
| Database | PostgreSQL (SQLAlchemy 2 async, Alembic) |
| Agent memory | Redis (short-term), PostgreSQL (long-term) |
| Frontend | React 19, TypeScript, Vite |
| Monitoring | OpenTelemetry, LangSmith, built-in metrics |
| Deployment | Docker Compose; AWS guide in [`docs/deployment-aws.md`](docs/deployment-aws.md) |

## Quick start (local models)

**Requirements:** Python 3.11+, Node.js 20+, Docker Desktop (or Docker Engine), and
[Ollama](https://ollama.com).

```bash
# 1. Clone and install
git clone https://github.com/sandeepchakravarthi/devagent-ai.git
cd devagent-ai
python -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
cd frontend && npm install && cd ..

# 2. Secrets: copy and edit (set JWT_SECRET and ADMIN_PASSWORD at least)
cp .env.example .env                 # Windows: copy .env.example .env

# 3. Start PostgreSQL + Redis, and build the sandbox image (once)
docker compose up -d postgres redis
docker build -f docker/sandbox.Dockerfile -t devagent-sandbox:latest docker

# 4. Pull a local coding model (default in config/config.dev.json)
ollama pull qwen2.5-coder:7b

# 5. Check that everything is reachable
devagent-admin check

# 6. Run the API and the UI (two terminals)
uvicorn devagent.main:create_app --factory --reload --app-dir backend --port 8000
cd frontend && npm run dev
```

Open <http://localhost:5173> and sign in with `ADMIN_EMAIL` / `ADMIN_PASSWORD` from `.env`.
The admin account is created automatically on first start. API docs are at
<http://localhost:8000/docs> in dev mode.

> **Model size matters.** 7B+ coding models (`qwen2.5-coder:7b`, `qwen2.5-coder:14b`) work well.
> Very small models (1–3B) often lose the output format or repeat themselves. The platform
> detects this, retries with stricter instructions and fails cleanly if the model cannot recover.

With `make` you can use the shortcuts instead: `make install infra sandbox-image`, then
`make backend` and `make frontend`. Run `make help` for the full list.

## Configuration

All settings live in **`config/config.<env>.json`**, where `DEVAGENT_ENV` selects `dev` or `prod`
(you can also point `DEVAGENT_CONFIG_PATH` at any file). The file is validated at startup:
unknown keys, missing models or unsafe values (such as a root sandbox user) stop the app with a
clear error.

**Secrets are never stored in JSON.** The config names the environment variable that holds each
one, and the value goes in `.env`:

```json
"openai-luna": { "provider": "openai", "model": "gpt-6-luna", "api_key_env": "OPENAI_API_KEY" }
```

| Section | What it controls |
|---|---|
| `llm.models` | Every model you can use: provider, model ID, URL, key variable, `extra_params` |
| `llm.agents` | Model, fallback models, temperature and max tokens per agent |
| `llm.default_model` / `allow_user_override` | Global default and whether users may choose models |
| `workflow` | Approval gates, retry limits, token budget per task, file limits, test patterns |
| `sandbox` | Image, CPU, memory, PIDs, timeout, network, runtime (gVisor), package allow-list |
| `review` | Which scanners run, the blocking severity, minimum coverage |
| `github` | Target repo, base branch, branch prefix, target folder, draft PRs, labels |
| `rbac` | Roles and their permissions |
| `paths`, `database`, `redis`, `checkpointer`, `monitoring`, `tools`, `memory`, `runner` | Infrastructure |

See [`docs/configuration.md`](docs/configuration.md) for every key.

## Using cloud models

1. Put the key in `.env`, for example `OPENAI_API_KEY=sk-...`.
2. Use the model:
   - **for everyone:** set `llm.default_model` (or `llm.agents.<agent>.model`) in the config to a
     key from `llm.models`, such as `"openai-luna"`;
   - **for one task:** choose it on the *New task* page. Local and cloud models are listed
     separately, and models whose key is missing are disabled.
3. To add a model, add an entry to `llm.models`. Supported providers are `ollama`, `openai`,
   `anthropic`, `gemini`, `groq` and `openai_compatible` (LM Studio, vLLM and similar).

A mixed setup works well: a strong cloud model for the Planner and Reviewer, and a free local
model for the Developer and Debugger. `fallback_models` switches to another model automatically
when one fails.

## GitHub pull requests

Create a **fine-grained personal access token** limited to **one repository**, with
*Contents: Read and write* and *Pull requests: Read and write*. Put it in `.env` as `GITHUB_TOKEN`,
then set `github.owner` and `github.repo` in the config. The repository must have at least one
commit.

Without a token, tasks still complete; the code can be downloaded as a zip from the UI.

## Security model

Generated code is untrusted. These defences are covered by tests in
`tests/integration/test_docker_sandbox.py`:

| Threat | Defence |
|---|---|
| Generated code attacks the host | Runs only in a throw-away container: non-root (uid 1000), `cap_drop: ALL`, `no-new-privileges`, read-only root filesystem, no host mounts |
| Data exfiltration or downloads | `network_disabled` while code runs; optional dependency install uses an allow-list and the network is detached before tests start |
| Fork bombs, infinite loops, memory bombs | PID, CPU, memory (no swap) and wall-clock limits; container killed and removed |
| Agent weakens tests to pass | Test files are hash-locked; edits are rejected and the Tester refuses to run if a locked test changed |
| Forged test reports | Pass/fail uses the real pytest exit code; reports are parsed with `defusedxml` and size limits |
| Path traversal from model output | Every path is validated (no absolute paths, `..`, `.git`, symlinks; extension allow-list) |
| Token theft through prompt injection | The GitHub token never enters the sandbox; it needs access to one repo only; PRs are drafts on new branches |
| Hardcoded secrets in generated code | Secret scan, bandit and ruff with `--ignore-nosec`, `--ignore-noqa`, `--isolated` (generated config cannot silence them) |
| Runaway cost | Retry limits plus a hard token budget per task |
| Unauthorized use | JWT auth (expiry, issuer, algorithm pinned), bcrypt, RBAC, atomic approval claims |

In Docker Compose, the backend reaches Docker through a **socket proxy** that only allows the API
calls the sandbox needs. For stronger isolation set `"sandbox.runtime": "runsc"` (gVisor). More in
[`docs/security.md`](docs/security.md).

## Testing

```bash
pytest -m "not docker and not services and not ollama"   # fast suite, no external services
pytest -m docker                                         # real Docker sandbox and its security
pytest -m services                                       # real PostgreSQL + Redis (needs env vars)
ruff check backend tests && mypy                         # lint and types
cd frontend && npm run typecheck && npm test && npm run build
```

The suite covers the whole workflow with a scripted LLM: happy path, debugging loop, a blocked
test-tampering attempt, plan revision, review-driven revision, token budget, cut-off model
output, model overrides, MCP transport, and API auth and RBAC. It also includes real sandbox
escape attempts and a run that survives a restart on PostgreSQL. CI runs all of it on every push.

## Running everything in Docker

```bash
cp .env.example .env                                     # set secrets
docker compose --profile build build sandbox-image       # once
docker compose up -d --build                             # postgres, redis, backend, frontend
# optional: Ollama in Docker instead of on your machine
docker compose --profile local-llm up -d ollama
```

The UI is served at <http://localhost:8080>. Containers use `config/config.prod.json`. If Ollama
runs on your machine rather than in Docker, set the Ollama `api_base` in that file to
`http://host.docker.internal:11434`.

## Project structure

```
devagent-ai/
├── backend/devagent/
│   ├── agents/            # planner, developer, tester, debugger, reviewer, github_agent
│   ├── workflows/         # orchestration.py (LangGraph), state.py, guards.py (test lock)
│   ├── tools/             # code_executor.py (Docker sandbox), github_tools.py,
│   │                      # file_tools.py, mcp_server.py, client.py, reports.py
│   ├── llm/               # gateway.py (multi-provider wrapper), parsing.py
│   ├── memory/            # short_term.py (Redis), long_term.py (PostgreSQL lessons)
│   ├── api/               # FastAPI routes, schemas, auth dependencies
│   ├── db/                # SQLAlchemy models, session, Alembic migrations
│   ├── services/          # container (wiring), task runner, reporter
│   ├── core/              # config, security, logging, telemetry, exceptions
│   ├── prompts/           # agent prompt templates (Markdown)
│   ├── cli.py             # devagent-admin: check / create-user
│   └── main.py            # FastAPI app
├── config/                # config.dev.json, config.prod.json  ← all settings
├── frontend/              # React + TypeScript (Vite)
├── docker/                # sandbox, backend, frontend Dockerfiles; nginx.conf
├── tests/                 # unit/ and integration/ (workflow, API, sandbox, services)
├── docs/                  # architecture, configuration, security, AWS deployment
├── docker-compose.yml
├── pyproject.toml / requirements.txt
└── .env.example           # secrets only
```

## API overview

| Method | Path | Permission |
|---|---|---|
| POST | `/api/v1/auth/login` | public |
| GET | `/api/v1/auth/me` | signed in |
| GET | `/api/v1/models` | `task:read` |
| POST | `/api/v1/tasks` | `task:create` (+ `model:override` to choose models) |
| GET | `/api/v1/tasks`, `/tasks/{id}`, `/tasks/{id}/events`, `/tasks/{id}/llm-calls` | `task:read` |
| GET | `/api/v1/tasks/{id}/events/stream` | `task:read` (server-sent events) |
| GET | `/api/v1/tasks/{id}/download` | `task:read` (zip) |
| POST | `/api/v1/tasks/{id}/decision` | `task:approve` |
| POST | `/api/v1/tasks/{id}/cancel` | `task:cancel` |
| GET | `/api/v1/metrics/summary` | `metrics:read` |
| GET/POST/PATCH | `/api/v1/users` | admin |
| GET | `/health`, `/health/ready` | public |

## Limitations and roadmap

- Generates **new Python projects**; editing existing repositories is the next milestone.
- Runs execute in the API process (asyncio, limited by `runner.max_concurrent_tasks`). For
  horizontal scaling, move runs to a worker queue; LangGraph checkpoints already make runs
  resumable.
- Long-term memory uses keyword similarity; embeddings (pgvector) would improve recall.
- Fargate cannot run Docker-in-Docker; see the AWS guide for the supported setup.

## License

MIT — see [LICENSE](LICENSE).
