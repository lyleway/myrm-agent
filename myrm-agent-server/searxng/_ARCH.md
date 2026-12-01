# searxng/ 模块架构

## 架构概述

Bundled SearXNG instance config for local search (`myrm searxng` / docker-compose). Not application Python code — static files mounted read-only into the SearXNG container.

The instance key is not part of this config. The `searxng` service in `docker-compose.yaml` derives a fresh `SEARXNG_SECRET` on every container start and hands it to the image's own entrypoint, so no install shares a key, none is committed and none is written to disk. SearXNG itself refuses to start on its template key, but accepts an empty one, so the entrypoint script stops when it cannot derive a key. `tests/architecture/test_docker_compose_hardening.py` runs that script and pins the read-only mount.

## 文件清单

| 文件 | 职责 |
|------|------|
| `settings.yml` | SearXNG engine settings (languages, safe search, etc.); carries no `secret_key` |
| `limiter.toml` | Rate limiting for the local instance |
| `uwsgi.ini` | uWSGI process config when running SearXNG standalone |

## 依赖

- Consumed by root `scripts/myrm` (`searxng` subcommand) and `myrm-agent-server/docker-compose.yaml` SearXNG service volume mounts.
- Frontend region presets: `myrm-agent-frontend/src/lib/search/searxngPresets.ts` (aligned with harness `SEARXNG_REGION_PRESETS`).
