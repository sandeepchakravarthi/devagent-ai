# Sandbox image for running AI-generated code and tests.
#
# Generated code runs here with no network, a read-only root filesystem, a
# non-root user, no Linux capabilities and CPU/memory/PID limits (all set at
# run time by backend/devagent/tools/code_executor.py). Common packages are
# pre-installed so tests can run without network access.
#
# Build:  docker build -f docker/sandbox.Dockerfile -t devagent-sandbox:latest docker
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

COPY sandbox-requirements.txt /opt/sandbox-requirements.txt
RUN pip install --no-cache-dir -r /opt/sandbox-requirements.txt \
    && groupadd --gid 1000 sandbox \
    && useradd --uid 1000 --gid 1000 --no-create-home --shell /usr/sbin/nologin sandbox \
    && mkdir -p /workspace \
    && chown sandbox:sandbox /workspace

USER 1000:1000
WORKDIR /workspace
CMD ["sleep", "infinity"]
