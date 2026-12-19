"""``start`` on ``/ws/recording`` when the page does not answer, and when a recording already runs.

A page whose cross-site iframe is stuck in a script loop does not answer the registration of the capture binding.
``ActionCaptureEngine.start`` gives up within its budget; the route answers with an ``error`` message and keeps the
connection open (``ping`` is answered, a later ``start`` works), instead of closing the socket on the exception.
The engine under test is the real one, on a fake page.
"""

from __future__ import annotations

import asyncio
import importlib
import time
from collections.abc import Awaitable, Callable

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from myrm_agent_harness.toolkits.browser.action_capture import capture_engine
from starlette.testclient import WebSocketTestSession

from app.api.browser_recording import router as browser_recording_router

_WS = "/browser/ws/recording"
_BUDGET_S = 0.05
_REGISTRATION_S = 0.3


class _FakeFrame:
    url = "http://example.test/"


class _Page:
    """Answers the registration of the binding only ``_REGISTRATION_S`` after it was asked."""

    url = "http://example.test/"
    main_frame = _FakeFrame()

    def __init__(self) -> None:
        self.registrations = 0

    async def expose_function(self, name: str, fn: Callable[[str], Awaitable[None]]) -> None:
        self.registrations += 1
        await asyncio.sleep(_REGISTRATION_S)

    def on(self, event: str, cb: object) -> None:
        pass

    def remove_listener(self, event: str, cb: object) -> None:
        pass

    async def evaluate(self, expr: str, *, isolated_context: bool = True) -> None:
        pass


async def _allow_origin(_ws: object) -> bool:
    return True


@pytest.fixture
def page(monkeypatch: pytest.MonkeyPatch) -> _Page:
    # `app.api.browser_recording.router` is the router object in the package namespace, so the module is imported by name.
    route_module = importlib.import_module("app.api.browser_recording.router")
    fake = _Page()
    monkeypatch.setattr(route_module, "_get_active_page", lambda: fake)
    monkeypatch.setattr(route_module, "verify_ws_origin", _allow_origin)
    monkeypatch.setattr(route_module, "register_session", lambda session: None)
    monkeypatch.setattr(capture_engine, "ATTACH_BUDGET_S", _BUDGET_S)
    return fake


@pytest.fixture
def client() -> TestClient:
    app = FastAPI(title="Browser Recording Test App")
    app.include_router(browser_recording_router, prefix="/browser")
    return TestClient(app)


def _first_start_gives_up(ws: WebSocketTestSession) -> dict[str, str]:
    """A start the page does not answer, and the wait until the registration it left running is answered."""
    ws.send_json({"type": "start"})
    refused: dict[str, str] = ws.receive_json()
    time.sleep(_REGISTRATION_S + 0.2)
    return refused


def test_a_start_the_page_does_not_answer_gets_an_error_and_the_connection_goes_on(client: TestClient, page: _Page) -> None:
    with client.websocket_connect(_WS) as ws:
        refused = _first_start_gives_up(ws)

        ws.send_json({"type": "ping"})
        pong = ws.receive_json()
        ws.send_json({"type": "start"})
        started = ws.receive_json()

    assert refused["type"] == "error"
    assert "did not accept the recording" in refused["message"]
    assert pong == {"type": "pong"}
    assert started["type"] == "session_started"
    assert started["mode"] == "auto"
    # The second start found the registration the first one left running.
    assert page.registrations == 1


def test_a_second_start_while_a_recording_runs_is_refused_and_the_recording_goes_on(client: TestClient, page: _Page) -> None:
    with client.websocket_connect(_WS) as ws:
        _first_start_gives_up(ws)
        ws.send_json({"type": "start"})
        first = ws.receive_json()

        ws.send_json({"type": "start"})
        refused = ws.receive_json()
        ws.send_json({"type": "stop"})
        stopped = ws.receive_json()

    assert first["type"] == "session_started"
    assert refused["type"] == "error"
    assert "already in progress" in refused["message"]
    assert stopped["type"] == "session_stopped"
    assert stopped["session_id"] == first["session_id"]
