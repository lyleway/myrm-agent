# syntax=docker/dockerfile:1.7
# MyrmAgent Frontend Static Image (Vite SPA served by Caddy)
#
# Multi-stage build: Bun builder -> static Caddy image.
# Build context must be the myrm-agent repository root.
#
# Manual build:
#   docker build -f myrm-agent-frontend/Dockerfile -t myrm-frontend .
#
# The image serves the SPA on :3000 by default. The SaaS control-plane stack also reuses this image as its
# TLS/routing Caddy (mounting its own Caddyfile) because the static dist lives at /srv/frontend.

# ============================================================================
# Stage 1: Static build (Bun runs Vite)
# ============================================================================
FROM oven/bun:1-alpine AS builder

RUN apk add --no-cache libc6-compat

WORKDIR /app/frontend
COPY myrm-agent-frontend/package.json myrm-agent-frontend/bun.lock ./
RUN bun install --frozen-lockfile
COPY myrm-agent-frontend/ ./
COPY shared /app/shared

# One image serves every deploy mode: the deploy mode and public URLs are injected at container start via runtime-config.js.
RUN bun run build

# ============================================================================
# Stage 3: Static Caddy server
# ============================================================================
FROM caddy:2-alpine

COPY --from=builder /app/frontend/dist /srv/frontend
COPY myrm-agent-frontend/Caddyfile /etc/caddy/Caddyfile
COPY myrm-agent-frontend/docker-entrypoint.sh /usr/bin/docker-entrypoint.sh

ENV MYRM_DEPLOY_MODE=sandbox

EXPOSE 3000

CMD ["/usr/bin/docker-entrypoint.sh"]
