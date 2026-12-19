# Deploying on AWS

The sandbox starts Docker containers, so the backend needs a **Docker daemon it controls**.
**AWS Fargate does not allow this** (no privileged mode, no Docker socket). Use one of the setups
below.

## Option A — single EC2 host (simplest)

1. Launch an EC2 instance (Ubuntu 24.04, `t3.xlarge` or larger; GPU instances such as `g5` if
   you run Ollama there) with Docker installed.
2. Use **Amazon RDS for PostgreSQL** and **ElastiCache for Redis**, or the Compose services for a
   small team.
3. Store secrets in **AWS Secrets Manager** or **SSM Parameter Store** and render them into
   `.env` at boot (or pass them as environment variables). Never bake them into images.
4. Clone the repo, then:
   ```bash
   docker compose --profile build build sandbox-image
   docker compose up -d --build backend frontend
   ```
5. Put an **Application Load Balancer** with an ACM certificate in front of the frontend
   (port 8080), and restrict the security group to the ALB.
6. Set `app.cors_origins` in `config/config.prod.json` to your domain.

## Option B — ECS on EC2 capacity

Run the backend as an ECS service on an **EC2 capacity provider** (not Fargate) with the Docker
socket proxy as a sidecar, RDS and ElastiCache for state, and the frontend on Fargate or
S3 + CloudFront (it is a static build plus an `/api` proxy). Keep `runner.max_concurrent_tasks`
in line with the instance size: each sandbox may use `sandbox.cpu_limit` and
`sandbox.memory_limit`.

## Hardening checklist

- [ ] Enable gVisor on the sandbox hosts and set `"sandbox.runtime": "runsc"`.
- [ ] Run sandboxes on a separate EC2 instance or Auto Scaling group from the API.
- [ ] GitHub token: fine-grained, one repository, Contents + Pull requests only; branch protection
      on `main`.
- [ ] Back up RDS (it holds tasks, users, checkpoints and lessons).
- [ ] Send traces to an OpenTelemetry collector (`monitoring.otel_exporter: "otlp"`) and logs (JSON)
      to CloudWatch.
- [ ] Put AWS WAF (rate limiting) in front of `/api/v1/auth/login`.
- [ ] Run `alembic upgrade head` on every deploy (the backend image does this on start).

## Local models on AWS

Run Ollama on a GPU instance (or as the `ollama` Compose profile on the same host) and point the
Ollama `api_base` entries in `config/config.prod.json` at it. Keep that port private to the VPC.
