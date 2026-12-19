# Security

DevAgent AI executes code written by a language model, so it treats every model output and every
generated file as **untrusted**.

## Sandbox (`backend/devagent/tools/code_executor.py`)

Every test run and static analysis gets a **fresh container**, removed afterwards:

| Control | Setting |
|---|---|
| User | `sandbox.user` (default `1000:1000`); root is rejected by config validation |
| Capabilities | `cap_drop: ALL`, `security_opt: no-new-privileges:true`, `privileged: false` |
| Filesystem | read-only root; project on a size-limited tmpfs; `/tmp` is `noexec` |
| Host access | no bind mounts; files streamed in with `tar` over `docker exec` stdin |
| Network | `network_disabled: true` while code runs |
| Resources | `nano_cpus`, `mem_limit` = `memswap_limit` (no swap), `pids_limit`, and `timeout -s KILL` plus an outer asyncio timeout |
| Runtime | optional `sandbox.runtime: "runsc"` (gVisor) for kernel-level isolation |

`tests/integration/test_docker_sandbox.py` runs real escape attempts: opening network
connections, writing to the root filesystem, running scripts from `/tmp`, looking for the Docker
socket, fork bombs, infinite loops, and forging the JUnit report.

### Dependency installation

Off by default (`sandbox.allow_dependency_install: false`): generated projects use the packages
pre-installed in `docker/sandbox-requirements.txt`. When enabled, only names in
`sandbox.allowed_packages` are installed (no URLs, VCS links or `-r` includes), in a separate
phase. The container's network is then **detached** before any generated code runs.

### Docker access

The backend needs to create containers. Running locally, it uses your Docker daemon. In
`docker-compose.yml` it talks to `tecnativa/docker-socket-proxy`, which exposes only the API
groups the sandbox uses (containers, exec, images, networks), not the raw socket. Anyone who
controls the backend can still start containers, so treat the backend host as sensitive. For
multi-tenant production, run sandboxes on a separate host or a managed sandbox service.

## Test integrity

The Developer writes the tests; once written they are **locked by SHA-256 hash**
(`workflows/guards.py`):

- the Debugger may not change or delete locked tests (changes are rejected and logged as `guard`
  events);
- the Tester refuses to run if a locked test changed;
- during a review revision, new tests may be added but locked ones still cannot change;
- pass/fail comes from the pytest **exit code**, not from report files the code could forge;
- coverage below `review.min_coverage_percent` is a review finding.

## Model output

- Paths: absolute paths, `..`, drive letters, null bytes, `.git`/`.github`, symlinks and
  disallowed extensions are rejected (`tools/file_tools.py`); writes use `O_NOFOLLOW`.
- Limits: `workflow.max_files_per_task` and `workflow.max_file_bytes`.
- Reports from the sandbox are parsed with `defusedxml` and size caps.

## Prompt injection and secrets

- The GitHub token is read only by the backend's GitHub client and never enters the sandbox or a
  prompt.
- Use a **fine-grained token restricted to one repository** (Contents + Pull requests).
- PRs are **drafts on new branches**; nothing is merged automatically, and `main` should have
  branch protection.
- Static analysis runs with `--isolated`, `--ignore-noqa` and `--ignore-nosec`, so generated
  config or comments cannot silence findings. A secret scanner flags hardcoded credentials in
  source files.

## Authentication and authorization

- Passwords: bcrypt (cost 12), 72-byte limit enforced, constant-time comparison against a dummy
  hash for unknown users (no user enumeration through timing).
- Tokens: HS256/384/512 JWT with `exp`, `iat`, `sub`, `iss` required; algorithm pinned (rejects
  `none`); secret from `JWT_SECRET` (at least 32 characters).
- RBAC from config: `admin` (`*`), `reviewer` (approve), `developer` (create, choose models),
  `viewer` (read). Approval claims are atomic, so two reviewers cannot both resume a run.
- The UI keeps the token in `sessionStorage` and sends it in the `Authorization` header (also
  for the event stream), never in URLs.

## Cost and abuse limits

`workflow.max_total_tokens_per_task`, `workflow.max_debug_attempts`, `workflow.max_review_rounds`,
`workflow.max_plan_revisions`, `runner.max_concurrent_tasks` and the LLM request timeout.

## Known gaps

- No rate limiting on `/auth/login`; put the API behind a gateway or WAF in production.
- The token in `sessionStorage` is readable by XSS; the UI renders all model output as text
  (no `dangerouslySetInnerHTML`) to limit that risk.
