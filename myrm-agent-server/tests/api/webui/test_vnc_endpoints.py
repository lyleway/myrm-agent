"""VNC and takeover endpoints: what each one answers, and that a missing harness module is a 501, not a crash."""

from __future__ import annotations

import sys
from collections.abc import Awaitable, Callable, Iterator
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException

from app.api.webui import vnc_routes
from app.api.webui.vnc_routes import TakeoverRequest


@pytest.fixture(autouse=True)
def _isolated_module_state() -> Iterator[None]:
    """The lazily created server and coordinator are process-wide; every test starts without them."""
    saved = (vnc_routes._vnc_server, vnc_routes._takeover_coordinator, vnc_routes._pre_takeover_snapshot)
    vnc_routes._vnc_server = None
    vnc_routes._takeover_coordinator = None
    vnc_routes._pre_takeover_snapshot = ""
    yield
    vnc_routes._vnc_server, vnc_routes._takeover_coordinator, vnc_routes._pre_takeover_snapshot = saved


def _server(*, available: bool = True, status: str = "running", error: str | None = None) -> MagicMock:
    info = SimpleNamespace(status=status, websocket_port=6081, password="pw", display_num=99, error=error)
    server = MagicMock()
    server.is_available.return_value = available
    server.get_info.return_value = info
    server.start = AsyncMock(return_value=info)
    server.stop = AsyncMock()
    return server


def _coordinator(state: str = "user_takeover") -> MagicMock:
    info = SimpleNamespace(state=state, started_at=1000.0, timeout_s=300, remaining_s=250)
    coordinator = MagicMock()
    coordinator.get_info.return_value = info
    coordinator.request_takeover = AsyncMock(return_value=info)
    coordinator.resume_agent = AsyncMock(return_value=info)
    return coordinator


class TestLazyModules:
    def test_the_server_and_the_coordinator_are_created_once(self) -> None:
        server = vnc_routes._get_vnc_server()
        coordinator = vnc_routes._get_takeover()

        assert server is not None
        assert coordinator is not None
        assert vnc_routes._get_vnc_server() is server
        assert vnc_routes._get_takeover() is coordinator

    def test_a_harness_without_the_vnc_module_has_neither(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setitem(sys.modules, "myrm_agent_harness.toolkits.vnc", None)

        assert vnc_routes._get_vnc_server() is None
        assert vnc_routes._get_takeover() is None


class TestStatus:
    async def test_a_missing_module_is_reported_unavailable(self) -> None:
        with patch.object(vnc_routes, "_get_vnc_server", return_value=None):
            response = await vnc_routes.vnc_status()

        assert (response.available, response.status, response.error) == (False, "unavailable", "VNC module not available")

    async def test_a_host_without_the_display_tools_is_reported_unavailable(self) -> None:
        vnc_routes._vnc_server = _server(available=False)

        response = await vnc_routes.vnc_status()

        assert response.available is False
        assert response.error == "VNC requires Linux with DISPLAY, x11vnc, and websockify"

    async def test_a_running_server_reports_its_connection_info(self) -> None:
        vnc_routes._vnc_server = _server()

        response = await vnc_routes.vnc_status()

        assert response.model_dump() == {
            "available": True,
            "status": "running",
            "websocket_port": 6081,
            "password": "pw",
            "display_num": 99,
            "error": None,
        }


class TestStartAndStop:
    @pytest.mark.parametrize("route", [vnc_routes.vnc_start, vnc_routes.vnc_stop])
    async def test_a_missing_module_is_a_501(self, route: Callable[[], Awaitable[object]]) -> None:
        with patch.object(vnc_routes, "_get_vnc_server", return_value=None), pytest.raises(HTTPException) as caught:
            await route()

        assert caught.value.status_code == 501

    @pytest.mark.parametrize(("status", "available"), [("running", True), ("error", False)])
    async def test_start_reports_whether_the_server_runs(self, status: str, available: bool) -> None:
        server = _server(status=status, error=None if available else "x11vnc missing")
        vnc_routes._vnc_server = server

        response = await vnc_routes.vnc_start()

        server.start.assert_awaited_once()
        assert (response.available, response.status) == (available, status)
        assert response.error == (None if available else "x11vnc missing")

    async def test_stop_stops_the_server(self) -> None:
        server = _server()
        vnc_routes._vnc_server = server

        assert await vnc_routes.vnc_stop() == {"status": "stopped"}
        server.stop.assert_awaited_once()


class TestTakeover:
    @pytest.mark.parametrize("route", [vnc_routes.vnc_takeover_state, vnc_routes.vnc_takeover, vnc_routes.vnc_resume])
    async def test_a_missing_module_is_a_501(self, route: Callable[[], Awaitable[object]]) -> None:
        with patch.object(vnc_routes, "_get_takeover", return_value=None), pytest.raises(HTTPException) as caught:
            await route()

        assert caught.value.status_code == 501

    async def test_the_state_is_what_the_coordinator_reports(self) -> None:
        vnc_routes._takeover_coordinator = _coordinator()

        response = await vnc_routes.vnc_takeover_state()

        assert response.model_dump() == {
            "state": "user_takeover",
            "started_at": 1000.0,
            "timeout_s": 300,
            "remaining_s": 250,
            "learned": False,
        }

    @pytest.mark.parametrize(("body", "reason"), [(TakeoverRequest(reason="captcha"), "captcha"), (None, "")])
    async def test_taking_control_passes_the_reason_on(self, body: TakeoverRequest | None, reason: str) -> None:
        coordinator = _coordinator()
        vnc_routes._takeover_coordinator = coordinator

        response = await vnc_routes.vnc_takeover(body)

        coordinator.request_takeover.assert_awaited_once_with(reason=reason)
        assert response.state == "user_takeover"

    @pytest.mark.parametrize(("pre_snapshot", "learned"), [("aria: page", True), ("", False)])
    async def test_resuming_says_whether_the_page_before_the_takeover_was_traced(self, pre_snapshot: str, learned: bool) -> None:
        coordinator = _coordinator("agent_active")
        vnc_routes._takeover_coordinator = coordinator
        vnc_routes._pre_takeover_snapshot = pre_snapshot

        response = await vnc_routes.vnc_resume()

        coordinator.resume_agent.assert_awaited_once()
        assert (response.state, response.learned) == ("agent_active", learned)
