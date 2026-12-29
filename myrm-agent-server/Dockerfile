# syntax=docker/dockerfile:1.7
# MyrmAgent Server Docker Image (open-source distribution)
#
# BUILD CONTEXT (required): myrm-agent repository root (contains myrm-agent-harness/,
# myrm-agent-server/ and shared/). The harness is built from this repository as a wheel;
# every other dependency is installed from uv.lock.
#
#   docker build -f myrm-agent-server/Dockerfile -t myrm-server .
#
# Cloud runtime image (non-root, no gosu): docker/Dockerfile.official

# China mainland mirror acceleration: docker build --build-arg USE_CN_MIRROR=1
ARG USE_CN_MIRROR
ARG APT_MIRROR

# ============================================================================
# Stage 1: Harness wheel (single pure-Python wheel, same artifact as PyPI)
# ============================================================================
FROM python:3.13-slim AS harness-wheel

ARG USE_CN_MIRROR

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

WORKDIR /build/myrm-agent-harness

COPY myrm-agent-harness/pyproject.toml myrm-agent-harness/README.md myrm-agent-harness/LICENSE ./
COPY myrm-agent-harness/src ./src

RUN if [ "${USE_CN_MIRROR}" = "1" ]; then \
      export UV_DEFAULT_INDEX="https://pypi.tuna.tsinghua.edu.cn/simple"; \
    fi; \
    uv build --wheel -o /wheels

# ============================================================================
# Stage 2: Builder
# ============================================================================
FROM python:3.13-slim AS builder

ARG USE_CN_MIRROR
ARG APT_MIRROR

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    UV_COMPILE_BYTECODE=1

RUN if [ "${USE_CN_MIRROR}" = "1" ] && [ -z "${APT_MIRROR}" ]; then \
      APT_MIRROR="mirrors.aliyun.com"; \
    fi; \
    if [ -n "${APT_MIRROR}" ]; then \
      sed -i "s|deb.debian.org|${APT_MIRROR}|g" /etc/apt/sources.list.d/debian.sources 2>/dev/null || true; \
    fi

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential gcc libolm-dev \
    && rm -rf /var/lib/apt/lists/*

COPY --from=harness-wheel /wheels /wheels

WORKDIR /build

COPY myrm-agent-server/pyproject.toml myrm-agent-server/uv.lock ./
COPY myrm-agent-server/app ./app
COPY myrm-agent-server/run.py ./run.py

ENV PATCHRIGHT_SKIP_BROWSER_DOWNLOAD=1 \
    PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1

RUN --mount=type=cache,target=/root/.cache/uv \
    if [ "${USE_CN_MIRROR}" = "1" ]; then \
      export UV_DEFAULT_INDEX="https://pypi.tuna.tsinghua.edu.cn/simple"; \
    fi; \
    uv venv \
    && uv sync --frozen --no-dev --all-extras --no-install-project --no-install-package myrm-agent-harness \
    && uv pip install --no-deps /wheels/myrm_agent_harness-*.whl

# ============================================================================
# Stage 3: Frontend static SPA (Vite dist, served by the Python server)
# ============================================================================
FROM oven/bun:1-alpine AS frontend-build

RUN apk add --no-cache libc6-compat

WORKDIR /app/frontend
COPY myrm-agent-frontend/package.json myrm-agent-frontend/bun.lock ./
RUN bun install --frozen-lockfile
COPY myrm-agent-frontend/ ./
COPY shared /app/shared

RUN bun run build

# ============================================================================
# Stage 4: Runtime
# ============================================================================
FROM python:3.13-slim AS runtime

LABEL maintainer="MyrmAgent"
LABEL description="MyrmAgent Server - AI Agent Backend"

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    DEPLOY_MODE=local \
    PORT=25808 \
    HOST=0.0.0.0 \
    MPLBACKEND=Agg \
    MATPLOTLIBRC=/opt/mpl-config/matplotlibrc \
    MPLCONFIGDIR=/tmp/matplotlib

RUN groupadd -r myrm && useradd -r -g myrm -m -d /home/myrm myrm

RUN apt-get update && apt-get install -y --no-install-recommends \
    curl ca-certificates xvfb x11vnc novnc websockify fluxbox \
    scrot xdotool xclip x11-utils at-spi2-core dbus-x11 gosu tini \
    fontconfig fonts-noto-cjk fonts-noto-color-emoji fonts-liberation \
    && fc-cache -f \
    && rm -rf /var/lib/apt/lists/*

COPY --from=builder /build/.venv /app/.venv
COPY --from=builder /build/app /app/app
COPY --from=builder /build/run.py /app/run.py
# The server reads its bundled seeds (prebuilt skills, agent templates, the recommended-skills manifest) from
# <root>/assets; without them a start finds nothing to seed and the Discover shelf is empty.
COPY myrm-agent-server/assets /app/assets
COPY myrm-agent-server/docker/entrypoint.sh /app/entrypoint.sh
RUN chmod +x /app/entrypoint.sh

COPY myrm-agent-server/docker/sandbox/matplotlibrc /opt/mpl-config/matplotlibrc
COPY shared /shared
COPY --from=frontend-build /app/frontend/dist /app/frontend_dist
ENV MYRM_FRONTEND_DIST_DIR=/app/frontend_dist

RUN /app/.venv/bin/python -m myrm_agent_harness.runtime.install_guard.verify --matplotlib-cjk \
    && rm -rf /tmp/_mpl_verify.png /tmp/matplotlib

WORKDIR /app
RUN mkdir -p /home/myrm/.myrm && chown -R myrm:myrm /home/myrm /app

ENV PATH="/app/.venv/bin:$PATH" VIRTUAL_ENV="/app/.venv"

EXPOSE 25808 6080

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD curl -f http://localhost:25808/health || exit 1

ENTRYPOINT ["/usr/bin/tini", "-g", "--", "/app/entrypoint.sh"]
CMD ["python", "run.py", "--skip-port-check", "--host", "0.0.0.0", "--port", "25808"]
