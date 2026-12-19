# DevAgent AI backend (FastAPI + LangGraph orchestrator).
# Build from the repository root:  docker build -f docker/backend.Dockerfile -t devagent-backend .
FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    DEVAGENT_ROOT=/app

WORKDIR /app

# Install dependencies first for better layer caching.
COPY pyproject.toml README.md ./
COPY backend/devagent/__init__.py backend/devagent/__init__.py
RUN pip install --no-cache-dir . && pip uninstall -y devagent-ai

COPY backend ./backend
COPY config ./config
COPY alembic.ini ./
RUN pip install --no-cache-dir --no-deps . \
    && groupadd --gid 10001 devagent \
    && useradd --uid 10001 --gid 10001 --create-home --shell /usr/sbin/nologin devagent \
    && mkdir -p /var/lib/devagent/workspaces /var/log/devagent \
    && chown -R devagent:devagent /var/lib/devagent /var/log/devagent

USER devagent
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health').status == 200 else 1)"

# Apply migrations, then start the API.
CMD ["sh", "-c", "alembic upgrade head && devagent-api"]
