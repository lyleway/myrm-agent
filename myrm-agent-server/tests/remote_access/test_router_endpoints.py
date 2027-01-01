"""The remote-access routes the pairing and voice tests do not reach: tunnel control, the pairing-token request rules, the
Mobile Hub spawn form and node events.

The app carries the middleware chain the server runs. The desktop's own page calls it as a loopback peer asking for the
loopback address; a paired phone calls it sealed, through a tunnel. The services behind the routes (tunnel daemon, agent,
project and chat stores, cron scheduler) are recorders, so each test pins what a route asks of them and what it answers.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from starlette.testclient import TestClient

from app.remote_access.pairing import (
    BROWSER_TAKEOVER_PURPOSE,
    MOBILE_HUB_CONTROL_PURPOSE,
    MOBILE_HUB_LIST_PURPOSE,
    create_pairing_token,
    parse_pairing_token,
)
from app.remote_access.tunnel_manager import TunnelState, TunnelStatus
from app.services.agent.agent_service import AgentService
from app.services.chat.chat_service import ChatService
from app.services.project.project_service import ProjectService
from tests.support.sealed_phone import SealedPhone

_BASE = "/api/v1/remote-access"
_LINK_BASE = "https://phone.example.com"


@pytest.fixture(autouse=True)
def _link_base(monkeypatch: pytest.MonkeyPatch) -> None:
    """The base a phone's link is built on is the one thing that depends on the machine's network."""
    monkeypatch.setattr("app.remote_access.pairing_links.resolve_mobile_link_base", AsyncMock(return_value=_LINK_BASE))


@pytest.fixture
def desktop(server_app: FastAPI) -> Iterator[TestClient]:
    """The desktop's own page calling its server."""
    with TestClient(server_app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000)) as client:
        yield client


def _data(answer: object) -> dict[str, object]:
    """The ``data`` of an answer, however it arrived."""
    assert isinstance(answer, dict)
    data = answer["data"]
    assert isinstance(data, dict)
    return data


def _as_phone(tunnel: TestClient, method: str, path: str, payload: object | None = None) -> tuple[int, object]:
    """One sealed call from a paired phone that holds the Mobile Hub token."""
    hub = create_pairing_token(purpose=MOBILE_HUB_LIST_PURPOSE)
    return SealedPhone(tunnel).call(method, f"{_BASE}{path}", hub, payload)


class _Tunnel:
    """A tunnel daemon answering with a scripted status and remembering how it was asked."""

    def __init__(self, status: TunnelStatus) -> None:
        self.current = status
        self.started_on: list[int] = []
        self.stops = 0

    def status(self) -> TunnelStatus:
        return self.current

    async def start(self, *, local_port: int) -> TunnelStatus:
        self.started_on.append(local_port)
        return self.current

    async def stop(self) -> TunnelStatus:
        self.stops += 1
        return self.current


@pytest.fixture
def daemon(monkeypatch: pytest.MonkeyPatch) -> _Tunnel:
    daemon = _Tunnel(TunnelStatus(state=TunnelState.RUNNING, public_url="https://abc.trycloudflare.com"))
    monkeypatch.setattr("app.api.remote_access.router.get_tunnel_manager", lambda: daemon)
    return daemon


def test_tunnel_status_reports_what_the_daemon_says(desktop: TestClient, daemon: _Tunnel) -> None:
    response = desktop.get(f"{_BASE}/tunnel/status")

    assert response.status_code == 200
    assert _data(response.json()) == {
        "state": "running",
        "publicUrl": "https://abc.trycloudflare.com",
        "error": "",
        "provider": "cloudflare_quick",
    }


def test_tunnel_start_opens_the_backend_port_unless_told_otherwise(
    desktop: TestClient, daemon: _Tunnel, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.server.runtime_dev_info import get_runtime_dev_info

    monkeypatch.setattr(
        "app.api.remote_access.router.get_runtime_dev_info",
        lambda: {**get_runtime_dev_info(), "backend_port": 18080},
    )
    assert _data(desktop.post(f"{_BASE}/tunnel/start", json={}).json())["state"] == "running"
    assert desktop.post(f"{_BASE}/tunnel/start", json={"local_port": 4321}).status_code == 200

    assert daemon.started_on == [18080, 4321]


def test_a_tunnel_that_fails_to_start_is_a_503_that_names_the_cause(desktop: TestClient, daemon: _Tunnel) -> None:
    daemon.current = TunnelStatus(state=TunnelState.ERROR, error="cloudflared binary not found in PATH")
    named = desktop.post(f"{_BASE}/tunnel/start", json={})
    daemon.current = TunnelStatus(state=TunnelState.ERROR)
    unnamed = desktop.post(f"{_BASE}/tunnel/start", json={})

    assert (named.status_code, named.json()["detail"]) == (503, "cloudflared binary not found in PATH")
    assert (unnamed.status_code, unnamed.json()["detail"]) == (503, "Tunnel start failed")


def test_tunnel_stop_stops_the_daemon_and_reports_it(desktop: TestClient, daemon: _Tunnel) -> None:
    daemon.current = TunnelStatus(state=TunnelState.STOPPED)

    data = _data(desktop.post(f"{_BASE}/tunnel/stop").json())

    assert (data["state"], data["publicUrl"], daemon.stops) == ("stopped", "", 1)


@pytest.mark.parametrize(
    ("payload", "detail"),
    [
        pytest.param({"purpose": "bogus"}, "Unsupported pairing token purpose", id="unknown-purpose"),
        pytest.param({"purpose": "mobile_ws"}, "Unsupported pairing token purpose", id="ticket-purpose-has-its-own-endpoint"),
        pytest.param(
            {"purpose": MOBILE_HUB_LIST_PURPOSE, "chat_id": "chat-a"},
            "mobile_hub_list tokens must not bind chat_id",
            id="hub-list-with-a-chat",
        ),
        pytest.param(
            {"purpose": MOBILE_HUB_CONTROL_PURPOSE}, "mobile_hub control tokens require chat_id", id="control-without-a-chat"
        ),
        pytest.param(
            {"purpose": BROWSER_TAKEOVER_PURPOSE}, "browser_takeover tokens require chat_id", id="takeover-without-a-chat"
        ),
    ],
)
def test_a_pairing_token_request_that_contradicts_its_purpose_is_refused(
    desktop: TestClient, payload: dict[str, str], detail: str
) -> None:
    response = desktop.post(f"{_BASE}/pairing-token", json=payload)

    assert (response.status_code, response.json()["detail"]) == (400, detail)


def test_a_phone_opening_a_session_must_name_the_chat(server_client: TestClient) -> None:
    status, answer = _as_phone(server_client, "POST", "/pairing-token", {"purpose": MOBILE_HUB_CONTROL_PURPOSE})

    assert (status, answer) == (400, {"detail": "chat_id required to open a session"})


def test_refreshing_without_a_token_is_a_401(desktop: TestClient) -> None:
    response = desktop.post(f"{_BASE}/pairing-token/refresh")

    assert (response.status_code, response.json()["detail"]) == (401, "Invalid or expired pairing token")


def test_spawn_options_list_the_agents_and_projects_a_phone_can_pick(
    server_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    agents = [
        SimpleNamespace(id="agent-1", display_name="Researcher", avatar="researcher.png"),
        SimpleNamespace(id="agent-2", display_name=None, avatar=None),
    ]
    get_agent_list = AsyncMock(return_value=(agents, 2))
    monkeypatch.setattr(AgentService, "get_agent_list", get_agent_list)
    projects = [{"id": "p1", "name": "Alpha", "color": "red"}, {"id": "p2", "name": "Beta"}]
    monkeypatch.setattr(ProjectService, "list_projects", AsyncMock(return_value=projects))

    status, answer = _as_phone(server_client, "GET", "/mobile/spawn-options")

    assert status == 200
    assert _data(answer) == {
        "agents": [
            {"id": "agent-1", "name": "Researcher", "avatar": "researcher.png"},
            {"id": "agent-2", "name": "agent-2", "avatar": None},
        ],
        "projects": [{"id": "p1", "name": "Alpha", "color": "red"}, {"id": "p2", "name": "Beta", "color": None}],
        "defaultAgentId": "agent-1",
    }
    get_agent_list.assert_awaited_once_with(page=1, page_size=100)


def test_spawn_options_name_no_default_agent_when_there_is_none(
    server_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(AgentService, "get_agent_list", AsyncMock(return_value=([], 0)))
    monkeypatch.setattr(ProjectService, "list_projects", AsyncMock(return_value=[]))

    status, answer = _as_phone(server_client, "GET", "/mobile/spawn-options")

    assert (status, _data(answer)) == (200, {"agents": [], "projects": [], "defaultAgentId": None})


@pytest.fixture
def stores(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """The chat and project stores behind the spawn form; the project the phone names exists unless a test says otherwise."""
    stores = SimpleNamespace(create_chat=AsyncMock(), get_project=AsyncMock(return_value=object()), move_chat=AsyncMock())
    monkeypatch.setattr(ChatService, "create_or_update_chat", stores.create_chat)
    monkeypatch.setattr(ProjectService, "get_project", stores.get_project)
    monkeypatch.setattr(ProjectService, "move_chat_to_project", stores.move_chat)
    return stores


def test_spawning_creates_the_chat_and_hands_back_a_token_for_that_chat_alone(
    server_client: TestClient, stores: SimpleNamespace
) -> None:
    status, answer = _as_phone(server_client, "POST", "/mobile/spawn", {"agent_id": "agent-1", "initial_message": "x" * 100})

    assert status == 200
    data = _data(answer)
    chat = stores.create_chat.await_args.args[0]
    assert (chat.chat_id, chat.title, chat.agent_id) == (data["chatId"], "x" * 80, "agent-1")
    token = parse_pairing_token(str(data["token"]))
    assert token is not None and (token["chat_id"], token["purpose"]) == (data["chatId"], MOBILE_HUB_CONTROL_PURPOSE)
    assert str(data["mobilePath"]).startswith(f"/mobile/status/{data['chatId']}#")
    assert data["mobileUrl"] == f"{_LINK_BASE}{data['mobilePath']}"
    stores.move_chat.assert_not_awaited()


def test_spawning_into_a_project_moves_the_new_chat_into_it(server_client: TestClient, stores: SimpleNamespace) -> None:
    payload = {"agent_id": "agent-1", "initial_message": "hello", "project_id": "p1"}

    status, answer = _as_phone(server_client, "POST", "/mobile/spawn", payload)

    assert status == 200
    stores.get_project.assert_awaited_once_with("p1")
    stores.move_chat.assert_awaited_once_with(_data(answer)["chatId"], "p1")


def test_spawning_into_a_project_that_is_gone_still_opens_the_chat(server_client: TestClient, stores: SimpleNamespace) -> None:
    stores.get_project.return_value = None
    payload = {"agent_id": "agent-1", "initial_message": "hello", "project_id": "gone"}

    status, _ = _as_phone(server_client, "POST", "/mobile/spawn", payload)

    assert status == 200
    stores.move_chat.assert_not_awaited()


class _Scheduler:
    """A cron scheduler that reports how many rules an event woke, or fails, and records what it was told."""

    def __init__(self, triggered: int = 0, error: Exception | None = None) -> None:
        self.triggered = triggered
        self.error = error
        self.events: list[tuple[str, str, dict[str, object]]] = []

    async def dispatch_system_event(self, *, source: str, event_type: str, payload: dict[str, object]) -> int:
        self.events.append((source, event_type, payload))
        if self.error is not None:
            raise self.error
        return self.triggered


def _serve_scheduler(monkeypatch: pytest.MonkeyPatch, scheduler: _Scheduler) -> None:
    monkeypatch.setattr("app.core.cron.adapters.setup.get_cron_scheduler", lambda: scheduler)


_EVENT = {"source": "phone", "event_type": "charging", "payload": {"level": 80}}


def test_a_node_event_wakes_the_rules_that_match_it(server_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    scheduler = _Scheduler(triggered=3)
    _serve_scheduler(monkeypatch, scheduler)

    status, answer = _as_phone(server_client, "POST", "/node/events", _EVENT)

    assert (status, _data(answer)) == (200, {"triggered": 3})
    assert scheduler.events == [("phone", "charging", {"level": 80})]


def test_a_node_event_the_scheduler_fails_on_wakes_nothing_and_says_why(
    server_client: TestClient, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _serve_scheduler(monkeypatch, _Scheduler(error=RuntimeError("scheduler offline")))

    with caplog.at_level(logging.WARNING, logger="app.api.remote_access.router"):
        status, answer = _as_phone(server_client, "POST", "/node/events", _EVENT)

    assert (status, _data(answer)) == (200, {"triggered": 0})
    assert "Node event dispatch failed: scheduler offline" in caplog.text
