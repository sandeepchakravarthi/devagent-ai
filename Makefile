# Developer shortcuts. On Windows without make, run the commands shown in README.md.
PY ?= python
SANDBOX_IMAGE ?= devagent-sandbox:latest

.PHONY: help install infra sandbox-image migrate backend frontend test test-docker lint format typecheck check clean

help:            ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk -F':.*?## ' '{printf "  %-15s %s\n", $$1, $$2}'

install:         ## Install backend (editable, with dev tools) and frontend dependencies
	$(PY) -m pip install -e ".[dev]"
	cd frontend && npm install

infra:           ## Start PostgreSQL and Redis in Docker
	docker compose up -d postgres redis

sandbox-image:   ## Build the isolated sandbox image generated code runs in
	docker build -f docker/sandbox.Dockerfile -t $(SANDBOX_IMAGE) docker

migrate:         ## Apply database migrations
	alembic upgrade head

backend:         ## Run the API with auto-reload (dev config)
	uvicorn devagent.main:create_app --factory --reload --app-dir backend --host 127.0.0.1 --port 8000

frontend:        ## Run the React dev server
	cd frontend && npm run dev

test:            ## Unit + integration tests (no Docker needed)
	$(PY) -m pytest -m "not docker and not services and not ollama"

test-docker:     ## Real sandbox tests (needs Docker + sandbox image)
	$(PY) -m pytest -m docker

lint:            ## Lint backend and frontend
	ruff check backend tests
	ruff format --check backend tests
	cd frontend && npm run typecheck

format:          ## Auto-format the backend
	ruff format backend tests
	ruff check --fix backend tests

typecheck:       ## Static type checking
	mypy

check:           ## Validate config and test connections (DB, Redis, Docker, LLMs)
	devagent-admin check

clean:           ## Remove caches and local runtime data
	rm -rf .pytest_cache .mypy_cache .ruff_cache var frontend/dist
