"""Fixtures shared by the relay tests: a scripted relay and a recording local WebUI, both on real loopback sockets."""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest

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
