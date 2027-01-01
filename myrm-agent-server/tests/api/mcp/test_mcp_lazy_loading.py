"""Lazy /mcp lifecycle: auth first, single build under concurrency, no readiness on failure, idempotent shutdown."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from collections.abc import AsyncIterator
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from fastapi import FastAPI
from starlette.responses import JSONResponse
from starlette.testclient import TestClient

from app.api.mcp import endpoint as endpoint_module
from app.api.mcp import setup_mcp_endpoint, shutdown_mcp_endpoint
from app.services.connect.service import VerifiedConnectToken

_SERVER_ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture(autouse=True)
def _clean_lazy_state() -> AsyncIterator[None]:
    async def _reset() -> None:
        await shutdown_mcp_endpoint()

    asyncio.run(_reset())
    yield
    asyncio.run(_reset())


def _echo_asgi_app(payload: dict[str, object] | None = None) -> object:
    async def backend(scope: object, receive: object, send: object) -> None:
        response = JSONResponse(payload or {"status": "ok"})
        await response(scope, receive, send)  # type: ignore[arg-type]

    return backend


def _valid_service() -> MagicMock:
    service = MagicMock()
    service.resolve_token.return_value = VerifiedConnectToken(profile_id="cursor", agent_id="default")
    return service


@pytest.mark.asyncio
async def test_concurrent_first_requests_build_the_backend_once() -> None:
    builds = 0

    async def fake_build() -> object:
        nonlocal builds
        builds += 1
        await asyncio.sleep(0)
        return _echo_asgi_app()

    app = FastAPI()
    await setup_mcp_endpoint(app)
    service = _valid_service()
    with (
        patch.object(endpoint_module, "_build_mcp_asgi_app", side_effect=fake_build),
        patch("app.services.connect.get_connect_service", return_value=service),
        patch("app.api.mcp.endpoint._memory_manager_for_agent", AsyncMock(return_value=MagicMock())),
        patch("app.api.mcp.endpoint.wiki_boundary_enabled_for_agent", AsyncMock(return_value=False)),
        patch("app.api.mcp.endpoint.is_desktop_control_enabled_for_agent", AsyncMock(return_value=False)),
    ):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8080") as client:
            responses = await asyncio.gather(
                client.post("/mcp/", headers={"Authorization": "Bearer one"}),
                client.post("/mcp/", headers={"Authorization": "Bearer two"}),
            )

    assert [response.status_code for response in responses] == [200, 200]
    assert builds == 1
    assert service.mark_ready.call_count == 2


@pytest.mark.asyncio
async def test_failed_backend_build_returns_503_without_marking_ready_then_recovers() -> None:
    app = FastAPI()
    await setup_mcp_endpoint(app)
    service = _valid_service()
    with (
        patch.object(endpoint_module, "_build_mcp_asgi_app", AsyncMock(side_effect=RuntimeError("boom"))),
        patch("app.services.connect.get_connect_service", return_value=service),
        patch("app.api.mcp.endpoint._memory_manager_for_agent", AsyncMock(return_value=MagicMock())),
        patch("app.api.mcp.endpoint.wiki_boundary_enabled_for_agent", AsyncMock(return_value=False)),
        patch("app.api.mcp.endpoint.is_desktop_control_enabled_for_agent", AsyncMock(return_value=False)),
    ):
        client = TestClient(app, base_url="http://127.0.0.1:8080", raise_server_exceptions=False)
        failed = client.post("/mcp/", headers={"Authorization": "Bearer token"})

    assert failed.status_code == 503
    assert failed.json() == {"error": "Memory scope unavailable"}
    service.mark_ready.assert_not_called()

    with (
        patch.object(endpoint_module, "_build_mcp_asgi_app", AsyncMock(return_value=_echo_asgi_app())),
        patch("app.services.connect.get_connect_service", return_value=service),
        patch("app.api.mcp.endpoint._memory_manager_for_agent", AsyncMock(return_value=MagicMock())),
        patch("app.api.mcp.endpoint.wiki_boundary_enabled_for_agent", AsyncMock(return_value=False)),
        patch("app.api.mcp.endpoint.is_desktop_control_enabled_for_agent", AsyncMock(return_value=False)),
    ):
        client = TestClient(app, base_url="http://127.0.0.1:8080", raise_server_exceptions=False)
        recovered = client.post("/mcp/", headers={"Authorization": "Bearer token"})

    assert recovered.status_code == 200
    service.mark_ready.assert_called_once_with("cursor")


@pytest.mark.asyncio
async def test_shutdown_is_idempotent_and_drops_the_cached_backend() -> None:
    builds = 0

    async def fake_build() -> object:
        nonlocal builds
        builds += 1
        return _echo_asgi_app()

    with patch.object(endpoint_module, "_build_mcp_asgi_app", side_effect=fake_build):
        first = await endpoint_module.ensure_mcp_app_ready()
        assert await endpoint_module.ensure_mcp_app_ready() is first
        assert builds == 1

        await shutdown_mcp_endpoint()
        await shutdown_mcp_endpoint()
        assert endpoint_module._lazy_mcp_app is None

        second = await endpoint_module.ensure_mcp_app_ready()
        assert second is not first
        assert builds == 2


@pytest.mark.asyncio
async def test_non_http_scope_never_resolves_the_lazy_backend() -> None:
    resolver = AsyncMock(side_effect=AssertionError("non-http must not build the backend"))
    pending = AsyncMock(side_effect=AssertionError("pending app must not be served"))
    middleware = endpoint_module._MCPTokenAuthMiddleware(pending, resolve_app=resolver)
    sent: list[dict[str, object]] = []

    async def send(message: dict[str, object]) -> None:
        sent.append(message)

    await middleware({"type": "websocket"}, AsyncMock(), send)

    assert sent == [{"type": "websocket.close", "code": 1008}]
    pending.assert_not_awaited()
    resolver.assert_not_awaited()

    other_send = AsyncMock()
    await middleware({"type": "lifespan"}, AsyncMock(), other_send)
    other_send.assert_not_awaited()
    pending.assert_not_awaited()
    resolver.assert_not_awaited()


def test_setup_and_rejected_requests_import_no_mcp_sdk_modules(tmp_path: Path) -> None:
    script = """
import asyncio
import json
import sys
import types
from unittest.mock import MagicMock, patch

from fastapi import FastAPI
from starlette.testclient import TestClient

from app.api.mcp import setup_mcp_endpoint
from app.services.connect.service import VerifiedConnectToken

service = MagicMock()
service.resolve_token.return_value = None
with patch("app.services.connect.get_connect_service", return_value=service):
    app = FastAPI()
    asyncio.run(setup_mcp_endpoint(app))
    client = TestClient(app, base_url="http://127.0.0.1:8080")
    missing = client.get("/mcp/")
    rejected = client.post("/mcp/", headers={"Authorization": "Bearer invalid"})
loaded = sorted(name for name in sys.modules if name == "mcp" or name.startswith("mcp."))
print("RESULT " + json.dumps({
    "missing": missing.status_code,
    "rejected": rejected.status_code,
    "mcp_modules": loaded,
}))
"""
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(
        [str(_SERVER_ROOT), str(_SERVER_ROOT.parent / "myrm-agent-harness" / "src")]
    )
    completed = subprocess.run(
        [sys.executable, "-c", script],
        cwd=_SERVER_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr[-3000:]
    result_line = next(line for line in completed.stdout.splitlines() if line.startswith("RESULT "))
    payload = json.loads(result_line.removeprefix("RESULT "))
    assert payload == {"missing": 401, "rejected": 403, "mcp_modules": []}
