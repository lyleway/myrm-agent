"""Reads of the recording router: the session-detail endpoint and the page a recording attaches to."""

from __future__ import annotations

import importlib
from collections.abc import Iterator
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from myrm_agent_harness.toolkits.browser.action_capture import ActionStep, ActionType, CaptureSession
from myrm_agent_harness.toolkits.browser.session import BrowserSession

from app.api.browser_recording import router as browser_recording_router
from app.services.browser_recording import session_manager

_SESSION_ID = "sess-detail"


@pytest.fixture
def recording_client() -> TestClient:
    """Minimal app exposing only the browser-recording router."""
    app = FastAPI(title="Browser Recording Test App")
    app.include_router(browser_recording_router, prefix="/browser")
    return TestClient(app)


@pytest.fixture
def registered_session() -> Iterator[CaptureSession]:
    """A stopped recording session holding two clicks, removed again afterwards."""
    session = CaptureSession(session_id=_SESSION_ID, status="stopped")
    for seq, selector in enumerate(("#user", "#go"), start=1):
        session.add_step(ActionStep(seq=seq, action=ActionType.CLICK, selector=selector, url="https://example.com"))
    session_manager.register_session(session)
    yield session
    session_manager.remove_session(_SESSION_ID)


def test_session_detail_lists_every_step_in_order_and_counts_them(
    recording_client: TestClient, registered_session: CaptureSession
) -> None:
    response = recording_client.get(f"/browser/recording/sessions/{_SESSION_ID}")

    assert response.status_code == 200
    body = response.json()
    assert body["session_id"] == _SESSION_ID
    assert body["status"] == "stopped"
    assert body["step_count"] == len(registered_session.steps) == 2
    assert [(step["seq"], step["selector"]) for step in body["steps"]] == [(1, "#user"), (2, "#go")]


def test_session_detail_of_an_unknown_session_is_not_found(recording_client: TestClient) -> None:
    assert recording_client.get("/browser/recording/sessions/never-recorded").status_code == 404


def _active_page_with(monkeypatch: pytest.MonkeyPatch, session: object | None) -> object | None:
    """Run the router's page lookup against a gateway whose first active browser session is ``session``."""
    gateway = MagicMock()
    gateway.get_first_active_browser_session.return_value = session
    monkeypatch.setattr("app.services.agent.gateway.get_agent_gateway", lambda: gateway)
    route_module = importlib.import_module("app.api.browser_recording.router")
    return route_module._get_active_page()


def test_the_active_page_is_the_page_of_the_active_browser_session(monkeypatch: pytest.MonkeyPatch) -> None:
    page = object()
    session = MagicMock(spec=BrowserSession)
    session.get_active_page.return_value = page

    assert _active_page_with(monkeypatch, session) is page


def test_without_a_browser_session_there_is_no_active_page(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _active_page_with(monkeypatch, None) is None


def test_only_a_real_browser_session_is_asked_for_its_page(monkeypatch: pytest.MonkeyPatch) -> None:
    look_alike = SimpleNamespace(get_active_page=lambda: object())

    assert _active_page_with(monkeypatch, look_alike) is None


def test_a_browser_session_that_cannot_name_its_page_yields_no_active_page(monkeypatch: pytest.MonkeyPatch) -> None:
    session = MagicMock(spec=BrowserSession)
    session.get_active_page.side_effect = RuntimeError("no tab")

    assert _active_page_with(monkeypatch, session) is None
