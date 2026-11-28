"""The terminal API against real pseudo terminals: who may reach one, and how one is opened, listed and ended."""

from __future__ import annotations

import dataclasses
import importlib
import sys
from pathlib import Path

import pytest
from myrm_agent_harness.api.terminal import Terminal, TerminalUnavailableError
from starlette.testclient import TestClient

from app.platform_utils.deployment_capabilities import get_deployment_capabilities
from app.remote_access.mobile_gate import is_mobile_remote_control_path
from app.services.terminal import availability
from app.services.terminal.errors import LaunchFailure, TerminalLaunchError
from app.services.terminal.launch import Launch
from app.services.terminal.manager import TerminalManager
from tests.support.terminal_api import PREFIX, closed_with, open_session, program_launch, stream

# Not ``import app.api.terminal.router``: the package exports its ``router`` object under the same name, so the
# attribute lookup would find that object and not the module.
router_module = importlib.import_module("app.api.terminal.router")

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="drives a Python child through a POSIX pty")


# --- availability and the gates ---------------------------------------------------------------------------------------


def test_a_terminal_is_available_where_the_deployment_and_the_machine_allow_it(client: TestClient) -> None:
    assert client.get(f"{PREFIX}/availability").json() == {"available": True, "reason": None}


def test_a_deployment_that_gives_users_no_shell_refuses_every_terminal_request(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        availability,
        "get_deployment_capabilities",
        lambda: dataclasses.replace(get_deployment_capabilities(), allows_interactive_terminal=False),
    )

    assert client.get(f"{PREFIX}/availability").json() == {"available": False, "reason": "deployment"}
    assert client.post(f"{PREFIX}/sessions", json={}).status_code == 403
    assert client.get(f"{PREFIX}/sessions").status_code == 403
    assert client.delete(f"{PREFIX}/sessions/any").status_code == 403
    with stream(client, "any") as ws:
        assert closed_with(ws) == 4403


@pytest.mark.parametrize("zone", ["remote_exposed", "unknown", "somewhere_else"])
def test_a_connection_that_is_not_trusted_with_a_shell_is_offered_no_terminal(
    client: TestClient, manager: TerminalManager, zone: str
) -> None:
    opened = open_session(client)
    headers = {"x-test-zone": zone}

    assert client.get(f"{PREFIX}/availability", headers=headers).json() == {"available": False, "reason": "remote"}
    assert client.post(f"{PREFIX}/sessions", json={}, headers=headers).status_code == 403
    assert client.get(f"{PREFIX}/sessions", headers=headers).status_code == 403
    assert client.delete(f"{PREFIX}/sessions/{opened['id']}", headers=headers).status_code == 403
    with client.websocket_connect(f"{PREFIX}/sessions/{opened['id']}/stream", headers=headers) as ws:
        assert closed_with(ws) == 4403
    assert manager.get("alice", str(opened["id"])).attached == 0
    assert [session["id"] for session in client.get(f"{PREFIX}/sessions").json()] == [opened["id"]]


def test_the_server_s_own_network_is_trusted_with_a_shell_like_the_machine_itself(client: TestClient) -> None:
    """A loopback, LAN or Tailscale connection all arrive as ``local_trusted``; the deployment gate still comes first."""
    assert client.get(f"{PREFIX}/availability", headers={"x-test-zone": "local_trusted"}).json()["available"] is True


def test_a_machine_that_cannot_host_a_terminal_says_so(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(availability, "terminal_supported", lambda: False)

    assert client.get(f"{PREFIX}/availability").json() == {"available": False, "reason": "host"}
    assert client.post(f"{PREFIX}/sessions", json={}).status_code == 503


def test_a_machine_that_fails_to_make_a_pseudo_terminal_is_unavailable_not_broken(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def no_pty(*args: object, **kwargs: object) -> Terminal:
        raise TerminalUnavailableError("no ptys left")

    monkeypatch.setattr(router_module, "terminal_manager", lambda: TerminalManager(opener=no_pty))

    assert client.post(f"{PREFIX}/sessions", json={}).status_code == 503


def test_a_paired_phone_cannot_reach_the_terminal() -> None:
    for path in (
        f"{PREFIX}/availability",
        f"{PREFIX}/sessions",
        f"{PREFIX}/sessions/abc",
        f"{PREFIX}/sessions/abc/stream",
        "/ws/terminal/stream",
    ):
        assert not is_mobile_remote_control_path(path), path


# --- opening, listing and ending -------------------------------------------------------------------------------------


def test_a_terminal_is_opened_listed_and_ended(client: TestClient) -> None:
    opened = open_session(client, chat_id="chat-1", columns=100, rows=30)

    assert opened["kind"] == "shell"
    assert opened["program"] == Path(sys.executable).stem
    assert (opened["columns"], opened["rows"], opened["exit_code"], opened["chat_id"]) == (100, 30, None, "chat-1")
    assert client.get(f"{PREFIX}/sessions").json() == [opened]
    assert client.get(f"{PREFIX}/sessions", params={"chat_id": "chat-1"}).json() == [opened]
    assert client.get(f"{PREFIX}/sessions", params={"chat_id": "other"}).json() == []

    assert client.delete(f"{PREFIX}/sessions/{opened['id']}").status_code == 204

    assert client.get(f"{PREFIX}/sessions").json() == []
    assert client.delete(f"{PREFIX}/sessions/{opened['id']}").status_code == 404


def test_a_terminal_belongs_to_the_user_who_opened_it(client: TestClient) -> None:
    opened = open_session(client, "alice")
    url = f"{PREFIX}/sessions/{opened['id']}"

    assert client.get(f"{PREFIX}/sessions", headers={"x-test-user": "bob"}).json() == []
    assert client.delete(url, headers={"x-test-user": "bob"}).status_code == 404
    with stream(client, str(opened["id"]), "bob") as stolen:
        assert closed_with(stolen) == 4404
    assert [session["id"] for session in client.get(f"{PREFIX}/sessions").json()] == [opened["id"]]


def test_a_stream_of_a_terminal_that_does_not_exist_is_closed_with_not_found(client: TestClient) -> None:
    with stream(client, "nope") as ws:
        assert closed_with(ws) == 4404


@pytest.mark.parametrize(
    "body",
    [
        {"kind": "login"},
        {"kind": "shell", "backend": "claude"},
        {"kind": "shell", "account": "work"},
        {"columns": 0},
        {"rows": 1001},
        {"kind": "nonsense"},
        {"chat_id": ""},
    ],
)
def test_a_request_that_does_not_make_sense_is_refused(client: TestClient, body: dict[str, object]) -> None:
    assert client.post(f"{PREFIX}/sessions", json=body).status_code == 422


@pytest.mark.parametrize(
    ("reason", "status"),
    [
        (LaunchFailure.WORKSPACE_MISSING, 404),
        (LaunchFailure.UNKNOWN_BACKEND, 400),
        (LaunchFailure.NOT_ALLOWED, 403),
        (LaunchFailure.NOT_INSTALLED, 409),
        (LaunchFailure.BAD_ACCOUNT, 400),
        (LaunchFailure.UNUSABLE, 500),
    ],
)
def test_every_reason_a_launch_can_fail_has_its_own_status(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, reason: LaunchFailure, status: int
) -> None:
    async def failing(chat_id: str | None) -> Launch:
        raise TerminalLaunchError(reason, "It did not work")

    monkeypatch.setattr(router_module, "shell_launch", failing)

    response = client.post(f"{PREFIX}/sessions", json={})

    assert (response.status_code, response.json()["detail"]) == (status, "It did not work")


def test_no_launch_failure_is_left_without_a_status() -> None:
    assert set(router_module._LAUNCH_STATUS) == set(LaunchFailure)


def test_a_login_terminal_is_a_login_of_the_cli_in_the_account(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[tuple[str, str | None, bool]] = []

    async def login(backend: str, account: str | None, *, remote: bool) -> Launch:
        asked.append((backend, account, remote))
        return await program_launch(None)

    monkeypatch.setattr(router_module, "login_launch", login)

    opened = open_session(client, kind="login", backend="claude", account="work", remote=True)

    assert asked == [("claude", "work", True)]
    assert (opened["kind"], opened["backend"], opened["account"]) == ("login", "claude", "work")


def test_a_user_cannot_hold_more_running_terminals_than_the_limit(client: TestClient) -> None:
    for _ in range(3):
        open_session(client)

    response = client.post(f"{PREFIX}/sessions", json={})

    assert response.status_code == 429
    assert [session["id"] for session in client.get(f"{PREFIX}/sessions", headers={"x-test-user": "bob"}).json()] == []
    open_session(client, "bob")
