# syntax=docker/dockerfile:1
# Multi-stage build: Node builds the React UI, Python runtime serves API + UI (spec §4.2). No model weights.

FROM node:26-slim AS frontend
WORKDIR /src/frontend
RUN corepack enable && corepack prepare pnpm@12.23.0 --activate
COPY frontend/package.json frontend/pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile
COPY frontend/ ./
RUN pnpm run build

FROM python:3.14-slim AS runtime
COPY --from=ghcr.io/astral-sh/uv:0.13.10 /uv /uvx /usr/local/bin/
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never \
    DATA_DIR=/data LISTEN_HOST=0.0.0.0 LISTEN_PORT=8765
RUN apt-get update && apt-get install -y --no-install-recommends bubblewrap \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 10001 app && mkdir -p /data && chown app:app /data
WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project
COPY src/ src/
COPY fixtures/ fixtures/
RUN uv sync --frozen --no-dev
COPY --from=frontend /src/frontend/dist frontend/dist
USER app
VOLUME ["/data"]
EXPOSE 8765
# LISTEN_HOST=0.0.0.0 inside the container: publish only to loopback on the host, e.g. -p 127.0.0.1:8765:8765
CMD ["/app/.venv/bin/health-research", "serve"]
