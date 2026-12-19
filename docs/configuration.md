# Configuration reference

The app loads `config/config.<DEVAGENT_ENV>.json` (`dev` by default) or the file in
`DEVAGENT_CONFIG_PATH`. Relative paths are resolved against the repository root. The file is
validated by `backend/devagent/core/config.py`: **unknown keys are errors**, so typos fail fast.

Secrets are never stored in the JSON. Keys ending in `_env` hold the **name** of an environment
variable (set in `.env`).

## Environment variables (`.env`)

| Variable | Used for |
|---|---|
| `DEVAGENT_ENV` | `dev` or `prod`: selects the config file |
| `DEVAGENT_CONFIG_PATH` | optional explicit config file (for example `config/config.local.json`) |
| `DATABASE_URL` | SQLAlchemy async URL, e.g. `postgresql+asyncpg://user:pass@host:5432/db` |
| `CHECKPOINT_DATABASE_URL` | psycopg URL for LangGraph checkpoints, e.g. `postgresql://user:pass@host:5432/db` |
| `REDIS_URL` | `redis://host:6379/0` |
| `JWT_SECRET` | at least 32 random characters |
| `ADMIN_EMAIL`, `ADMIN_PASSWORD` | the first admin, created when no users exist |
| `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`, `GROQ_API_KEY` | cloud models (only those you use) |
| `GITHUB_TOKEN` | fine-grained token for the single target repo |
| `LANGSMITH_API_KEY` | optional tracing |
| `DOCKER_HOST` | optional, e.g. the socket proxy in Compose |

The variable names themselves are configurable (`database.url_env`, `auth.jwt_secret_env`, ...).

## `app`

| Key | Meaning |
|---|---|
| `name` | Shown in API docs; also the JWT issuer |
| `environment` | `dev`, `prod` or `test` |
| `debug` | Enables `/docs` (OpenAPI UI) |
| `host`, `port` | Where `devagent-api` listens |
| `api_prefix` | Prefix for all API routes (keep it in sync with `VITE_API_PREFIX`) |
| `cors_origins` | Allowed browser origins |
| `log_level`, `log_format` | `INFO`…; `console` or `json` |

## `paths`

`workspace_root` (task files), `logs_dir`, `prompts_dir` (agent prompt templates; edit them to
tune agent behaviour without touching code).

## `llm`

| Key | Meaning |
|---|---|
| `default_model` | Model key used when nothing more specific is set |
| `allow_user_override` | Let users with `model:override` choose models per task |
| `request_timeout_seconds`, `max_retries`, `retry_backoff_seconds` | Call robustness |
| `max_parse_retries` | Re-prompts when the output format is invalid or cut off |
| `models.<key>` | `provider` (`ollama`, `openai`, `anthropic`, `gemini`, `groq`, `openai_compatible`), `model`, `api_base`, `api_key_env`, `local`, `display_name`, `extra_params` |
| `agents.<planner/developer/debugger/reviewer>` | `model` (null = default), `fallback_models`, `temperature`, `max_tokens` |

`extra_params` is passed to the provider unchanged. For Ollama, use it to enlarge the context
window and reduce repetition: `{"num_ctx": 16384, "repeat_penalty": 1.1}`.

## `workflow`

| Key | Meaning |
|---|---|
| `require_plan_approval`, `require_pr_approval` | Human-in-the-loop gates |
| `max_plan_revisions`, `max_debug_attempts`, `max_review_rounds` | Loop limits |
| `max_total_tokens_per_task` | Hard budget across all agents |
| `lock_tests_after_generation`, `test_file_patterns` | Test-integrity guard |
| `max_files_per_task`, `max_file_bytes`, `allowed_file_extensions` | Limits on generated files |
| `min_tests_required` | A run with fewer tests counts as failing |

## `sandbox`

`image`, `dockerfile`, `build_context`, `auto_build_image`, `docker_host_env`, `runtime`
(`runsc` for gVisor), `cpu_limit`, `memory_limit`, `pids_limit`, `timeout_seconds`, `workdir`,
`workspace_tmpfs_size`, `tmp_tmpfs_size`, `user` (never root), `network_disabled`,
`allow_dependency_install`, `install_network`, `install_timeout_seconds`, `allowed_packages`,
`pytest_args`, `max_output_chars`.

## `review`

`run_bandit`, `run_ruff`, `run_secret_scan`, `llm_review`, `block_on_severity`
(`info`…`critical`), `min_coverage_percent`, `coverage_issue_severity`.

## `github`

`api_url`, `token_env`, `owner`, `repo`, `base_branch`, `branch_prefix`, `target_dir` (folder in
the repo for generated code), `draft_pr`, `labels`, `request_timeout_seconds`.

## Others

| Section | Keys |
|---|---|
| `database` | `url_env`, `echo`, `pool_size`, `auto_create_tables` (dev only; prod uses Alembic) |
| `redis` | `url_env`, `key_prefix`, `short_term_ttl_seconds`, `max_messages_per_agent` |
| `auth` | `jwt_secret_env`, `jwt_algorithm`, `access_token_expire_minutes`, bootstrap admin env names, `min_password_length` |
| `rbac` | `roles` (role → permissions; `*` = all), `default_role` |
| `tools` | `transport` (`mcp` or `direct`), `mcp_server_name` |
| `memory` | `short_term_backend` (`redis` or `memory`), `long_term_enabled`, `max_lessons_in_prompt` |
| `runner` | `max_concurrent_tasks` |
| `checkpointer` | `backend` (`postgres` or `memory`), `url_env` |
| `monitoring` | LangSmith (`langsmith_*`) and OpenTelemetry (`otel_enabled`, `otel_service_name`, `otel_exporter`: `otlp`/`console`/`none`, `otel_endpoint`) |

Permissions used by the API: `task:create`, `task:read`, `task:approve`, `task:cancel`,
`model:override`, `metrics:read`, `user:manage` (admin only through `*`).
