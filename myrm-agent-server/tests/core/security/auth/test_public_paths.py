"""Public-path admission rules: only the liveness/readiness probes are open; diagnostics and operator routes are not."""

from __future__ import annotations

import pytest

from app.core.security.auth.public_paths import (
    PUBLIC_PATH_PREFIXES,
    PUBLIC_READ_ONLY_EXACT_PATHS,
    READ_ONLY_METHODS,
    is_loopback_only_public_path,
    is_public_path,
)
from tests.support.public_api_app import public_api_openapi

_MUTATING_METHODS = ("POST", "PUT", "PATCH", "DELETE")

_HEALTH_OPERATOR_ROUTES = (
    "/api/v1/health/database/reset",
    "/api/v1/health/database/safe-purge",
    "/api/v1/health/browser/orphans",
    "/api/v1/health/browser/test-cloud-connection",
    "/api/v1/health/browser/test-proxy-connection",
    "/api/v1/health/memory/profile/start",
    "/api/v1/health/memory/profile/stop",
    "/api/v1/health/repair-actions/cleanup_browser_orphans/execute",
)

_HEALTH_PROBES = ("/api/v1/health", "/api/v1/health/liveness", "/api/v1/health/ready")

_HEALTH_DIAGNOSTICS = (
    "/api/v1/health/",
    "/api/v1/health/doctor",
    "/api/v1/health/info",
    "/api/v1/health/metrics",
    "/api/v1/health/pressure",
    "/api/v1/health/resources",
    "/api/v1/health/update-status",
    "/api/v1/health/browser",
    "/api/v1/health/browser/doctor",
    "/api/v1/health/memory/history",
    "/api/v1/health/memory/search",
    "/api/v1/health/database/status",
)


@pytest.mark.parametrize("method", ["GET", "HEAD", "get"])
@pytest.mark.parametrize("path", _HEALTH_PROBES)
def test_health_probes_are_public_for_read_only_methods(path: str, method: str) -> None:
    assert is_public_path(path, method)


@pytest.mark.parametrize("method", ["GET", "HEAD", *_MUTATING_METHODS])
@pytest.mark.parametrize("path", _HEALTH_DIAGNOSTICS)
def test_health_diagnostics_are_not_public(path: str, method: str) -> None:
    assert not is_public_path(path, method)


@pytest.mark.parametrize("method", _MUTATING_METHODS)
@pytest.mark.parametrize("path", (*_HEALTH_OPERATOR_ROUTES, *_HEALTH_PROBES))
def test_health_operator_routes_and_probes_are_not_public_for_mutating_methods(path: str, method: str) -> None:
    assert not is_public_path(path, method)


@pytest.mark.parametrize(
    ("path", "method"),
    [
        ("/api/v1/public/artifact-share/token-1", "POST"),
        ("/api/v1/public/chat-share/token-1", "GET"),
        ("/api/v1/public/chat-share/token-1", "POST"),
        ("/webui/auth/login", "POST"),
        ("/health", "GET"),
    ],
)
def test_self_authenticating_and_discovery_routes_stay_public(path: str, method: str) -> None:
    assert is_public_path(path, method)


def test_regular_api_routes_are_not_public() -> None:
    assert not is_public_path("/api/v1/chats", "GET")


@pytest.mark.parametrize("path", ["/settings/account", "/chat/abc12345", "/assets/app-123.js", "/sw.js"])
def test_spa_shell_and_static_files_are_public_for_reads(path: str) -> None:
    assert is_public_path(path, "GET")
    assert is_public_path(path, "HEAD")
    assert not is_public_path(path, "POST")


@pytest.mark.parametrize("path", ["/api/v1/chats", "/v1/models", "/mem0/v3/memories/", "/ws/voice"])
def test_backend_namespaces_never_become_public_through_the_spa_rule(path: str) -> None:
    assert not is_public_path(path, "GET")


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("/docs", True),
        ("/docs/oauth2-redirect", True),
        ("/redoc", True),
        ("/openapi.json", True),
        ("/metrics", True),
        ("/health", False),
        ("/api/v1/chats", False),
        ("/docsomething", False),
    ],
)
def test_development_and_metrics_paths_are_marked_loopback_only(path: str, expected: bool) -> None:
    assert is_loopback_only_public_path(path) is expected


def test_every_public_probe_path_is_a_live_get_route() -> None:
    routes = public_api_openapi().paths
    stale = sorted(path for path in PUBLIC_READ_ONLY_EXACT_PATHS if "get" not in routes.get(path, {}))
    assert not stale, f"Public probe paths with no GET route behind them; remove them from public_paths.py: {stale}"

def _is_explicitly_public(path: str, method: str) -> bool:
    if method.upper() in READ_ONLY_METHODS and path in PUBLIC_READ_ONLY_EXACT_PATHS:
        return True
    return any(path == prefix or path.startswith(prefix) for prefix in PUBLIC_PATH_PREFIXES)


def test_every_registered_operation_exposure_matches_the_explicit_allowlist() -> None:
    """No API or WebUI operation becomes public implicitly through the SPA shell rule or a broad prefix."""
    routes = public_api_openapi().paths
    assert routes, "public router snapshot is empty"
    drift = [
        f"{method} {path} (public={is_public_path(path, method)}, explicit={_is_explicitly_public(path, method)})"
        for path, methods in routes.items()
        for method in methods
        if is_public_path(path, method) != _is_explicitly_public(path, method)
    ]
    assert not drift, "operation exposure drifted from the explicit allowlist:\n" + "\n".join(drift)
    assert any(method.upper() in READ_ONLY_METHODS and path in PUBLIC_READ_ONLY_EXACT_PATHS for path, methods in routes.items() for method in methods), (
        "no public probe route was found in the snapshot; the check would be vacuous"
    )

