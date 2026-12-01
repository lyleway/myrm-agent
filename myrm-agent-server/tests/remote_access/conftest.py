"""Fixtures shared by the relay tests: a scripted relay and a recording local WebUI, both on real loopback sockets."""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import pytest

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
    """A local WebUI that people outside this machine reach: remote mode on, its keys and tokens in a directory of its own."""
    monkeypatch.setenv("DEPLOY_MODE", "local")
    monkeypatch.setenv("WEBUI_MODE", "true")
    monkeypatch.setenv("WEBUI_REMOTE_MODE", "true")
    monkeypatch.setattr(settings.database, "state_dir", str(tmp_path))
    get_deploy_mode.cache_clear()
    from app.platform_utils.deployment_capabilities import _reset_capabilities_cache_for_testing

    _reset_capabilities_cache_for_testing()
    yield
    get_deploy_mode.cache_clear()
    _reset_capabilities_cache_for_testing()
