"""Fixtures shared by the remote-access tests: a scripted relay and a recording local WebUI on real loopback sockets, and the
server's own middleware chain around the remote-access routes."""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from starlette.testclient import TestClient

from app.config.deploy_mode import get_deploy_mode
from app.config.settings import settings
from tests.support.relay_rig import FakeRelay, WebUI, serve_asgi


@pytest.fixture
async def fake_relay() -> AsyncIterator[FakeRelay]:
    async with FakeRelay() as relay:
        yield relay


@pytest.fixture
async def webui() -> AsyncIterator[WebUI]:
    ui = WebUI()
    async with serve_asgi(ui) as port:
        ui.port = port
        yield ui


@pytest.fixture
def remote_webui(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """A local WebUI that people outside this machine reach: remote mode on, its keys, tokens and audit log in a directory of its own."""
    monkeypatch.setenv("DEPLOY_MODE", "local")
    monkeypatch.setenv("WEBUI_MODE", "true")
    monkeypatch.setenv("WEBUI_REMOTE_MODE", "true")
    monkeypatch.setattr(settings.database, "state_dir", str(tmp_path))
    monkeypatch.setattr("app.middleware.auth_audit.AUDIT_LOG_FILE", tmp_path / "logs" / "auth_audit.jsonl")
    get_deploy_mode.cache_clear()
    from app.platform_utils.deployment_capabilities import _reset_capabilities_cache_for_testing

    _reset_capabilities_cache_for_testing()
    yield
    get_deploy_mode.cache_clear()
    _reset_capabilities_cache_for_testing()


@pytest.fixture
def server_app(remote_webui: None) -> FastAPI:
    """The remote-access routes behind the middleware chain the server runs; a test may add the routes it needs before it starts."""
    from app.api.remote_access.router import router as remote_access_router
    from app.server.middlewares import register_middlewares

    app = FastAPI()
    app.include_router(remote_access_router, prefix="/api/v1/remote-access")
    register_middlewares(app)
    return app


@pytest.fixture
def server_client(server_app: FastAPI) -> Iterator[TestClient]:
    """A loopback peer calling the app, as the tunnel daemon and the relay connector do."""
    with TestClient(server_app, client=("127.0.0.1", 50000)) as client:
        yield client


@pytest.fixture
def protected_webui(remote_webui: None) -> None:
    """`remote_webui` with an admin and password protection on: whoever is not this machine has to sign in."""
    from app.services.webui import admin_store
    from app.services.webui.passwords import hash_password
    from app.services.webui.protection_store import set_password_protection_enabled

    admin_store.save_admin("admin", hash_password("Str0ng!Pass"))
    set_password_protection_enabled(True)
