"""Public HTTP paths that bypass single-tenant auth middleware."""

from __future__ import annotations

# Open to every method: static webui entrypoints, the browser-login handshake and routes that carry their own
# credential (the artifact-share and chat-share tokens). A share link is opened by someone who has no account here,
# so every link `core.security.share.share_links` can build must be listed.
PUBLIC_PATH_PREFIXES: tuple[str, ...] = (
    "/api/v1/public/artifact-share",
    "/api/v1/public/chat-share",
    "/api/v1/webui/welcome",
    "/webui/auth/",
    "/docs",
    "/redoc",
    "/openapi.json",
    "/metrics",
)

# Open to read-only methods: the liveness and readiness probes that load balancers, the control plane and the desktop
# shell poll before any session exists. Everything else under /api/v1/health (diagnostics, metrics, resource and
# browser state, operator actions) goes through normal admission, and the host allowlist applies to it as well.
PUBLIC_READ_ONLY_EXACT_PATHS: frozenset[str] = frozenset(
    {
        "/api/v1/health",
        "/api/v1/health/liveness",
        "/api/v1/health/ready",
    }
)

READ_ONLY_METHODS: frozenset[str] = frozenset({"GET", "HEAD"})

# Exact paths (no trailing slash variants).
PUBLIC_EXACT_PATHS: frozenset[str] = frozenset(
    {
        "/",
        "/favicon.ico",
        "/health",
    }
)


# Root namespaces owned by backend routers or infrastructure. Anything else reached with GET/HEAD is the SPA shell or
# one of its static files; the SPA fallback itself refuses backend-shaped paths with the standard 404 envelope.
BACKEND_RESERVED_PREFIXES: tuple[str, ...] = (
    "/api",
    "/webui",
    "/ws",
    "/v1",
    "/mem0",
    "/health",
    "/docs",
    "/redoc",
    "/openapi.json",
    "/metrics",
    "/proxy",
    "/llm-relay",
    "/tool-relay",
    "/tunnel-relay",
    "/vnc",
)

# Developer / scrape surfaces stay public on remote-exposed deployments but are open only to loopback on a local
# install: when the backend is reachable from the LAN these would otherwise expose API schemas and runtime metrics.
LOOPBACK_ONLY_PUBLIC_PREFIXES: tuple[str, ...] = ("/docs", "/redoc")
LOOPBACK_ONLY_PUBLIC_EXACT_PATHS: frozenset[str] = frozenset({"/openapi.json", "/metrics"})


def is_backend_reserved_path(path: str) -> bool:
    """Return True for paths under a backend-owned root namespace."""
    return any(path == prefix or path.startswith(f"{prefix}/") for prefix in BACKEND_RESERVED_PREFIXES)


def is_spa_shell_path(path: str) -> bool:
    """Return True for paths outside backend-owned namespaces, which the SPA static handler may serve."""
    return path.startswith("/") and not is_backend_reserved_path(path)


def is_loopback_only_public_path(path: str) -> bool:
    """Return True for public paths a non-loopback caller may use only on remote-exposed deployments."""
    if path in LOOPBACK_ONLY_PUBLIC_EXACT_PATHS:
        return True
    return any(path == prefix or path.startswith(f"{prefix}/") for prefix in LOOPBACK_ONLY_PUBLIC_PREFIXES)


def is_public_path(path: str, method: str) -> bool:
    """Return True when auth middleware should not require credentials for this request."""
    if path in PUBLIC_EXACT_PATHS or path.startswith(PUBLIC_PATH_PREFIXES):
        return True
    read_only = method.upper() in READ_ONLY_METHODS
    if read_only and path in PUBLIC_READ_ONLY_EXACT_PATHS:
        return True
    return read_only and is_spa_shell_path(path)


__all__ = [
    "BACKEND_RESERVED_PREFIXES",
    "LOOPBACK_ONLY_PUBLIC_EXACT_PATHS",
    "LOOPBACK_ONLY_PUBLIC_PREFIXES",
    "PUBLIC_EXACT_PATHS",
    "PUBLIC_PATH_PREFIXES",
    "PUBLIC_READ_ONLY_EXACT_PATHS",
    "READ_ONLY_METHODS",
    "is_backend_reserved_path",
    "is_loopback_only_public_path",
    "is_public_path",
    "is_spa_shell_path",
]
