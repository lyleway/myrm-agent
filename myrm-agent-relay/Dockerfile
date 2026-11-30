# Myrm relay image: a small ASGI service that lets a paired phone reach a desktop without opening a port on it.
#
# Build (the context is this directory):
#   docker build -t myrm-agent-relay .
#
# Run behind a TLS-terminating reverse proxy that forwards to port 8787 (see _ARCH.md for a Caddy example):
#   docker run -d --name myrm-relay --restart unless-stopped -p 127.0.0.1:8787:8787 \
#     -e MYRM_RELAY_TOKEN="$(openssl rand -hex 32)" myrm-agent-relay

FROM ghcr.io/astral-sh/uv:0.12.7 AS uv

# ============================================================================
# Stage 1: dependencies and the project, from the lock file
# ============================================================================
FROM python:3.13-slim-bookworm AS build

COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never

WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project
COPY src ./src
RUN uv sync --locked --no-dev

# ============================================================================
# Stage 2: runtime, without uv or build tools, as an unprivileged user
# ============================================================================
FROM python:3.13-slim-bookworm AS runtime

RUN useradd --system --no-create-home --uid 10001 relay
COPY --from=build --chown=relay:relay /app /app
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1

USER relay
WORKDIR /app
EXPOSE 8787

# The relay holds no state, so a restart only makes desktops reconnect (they do, with backoff).
HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8787/healthz', timeout=2)"]

ENTRYPOINT ["myrm-agent-relay"]
