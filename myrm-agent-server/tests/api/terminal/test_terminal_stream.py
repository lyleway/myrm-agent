"""The stream of a terminal: what is typed reaches the process, its output reaches every client, and a client may leave."""

from __future__ import annotations

import asyncio
import importlib
import json
import sys
from collections.abc import AsyncIterator, Mapping, Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest
from fastapi import WebSocket
from myrm_agent_harness.api.terminal import TerminalSize
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.services.terminal.attachment import Attachment
from app.services.terminal.launch import Launch
from app.services.terminal.manager import TerminalManager
from app.services.terminal.session import SessionKind, TerminalSession
from tests.support.fake_terminal import FakeTerminal, settle, wait_until
from tests.support.terminal_api import PREFIX, closed_with, open_session, read_exit, read_until, stream

stream_module = importlib.import_module("app.api.terminal.stream")

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="drives a Python child through a POSIX pty")


# --- watching and typing ---------------------------------------------------------------------------------------------


def test_what_is_typed_reaches_the_process_and_what_it_prints_comes_back(client: TestClient) -> None:
    opened = open_session(client)

    with stream(client, str(opened["id"])) as ws:
        read_until(ws, b"ready")
        ws.send_bytes(b"hello\n")
        assert b"got:hello" in read_until(ws, b"got:hello")


def test_a_resize_reaches_the_process(client: TestClient) -> None:
    opened = open_session(client)

    with stream(client, str(opened["id"])) as ws:
        read_until(ws, b"ready")
        ws.send_text(json.dumps({"type": "resize", "columns": 120, "rows": 40}))
        read_until(ws, b"size:120x40")


def test_the_end_of_the_process_is_reported_with_its_exit_code(client: TestClient) -> None:
    opened = open_session(client)

    with stream(client, str(opened["id"])) as ws:
        read_until(ws, b"ready")
        ws.send_bytes(b"quit\n")
        assert read_exit(ws) == {"type": "exit", "exit_code": 7}

    assert client.get(f"{PREFIX}/sessions").json()[0]["exit_code"] == 7


def test_a_client_that_comes_back_is_shown_what_it_missed_and_the_terminal_still_runs(client: TestClient) -> None:
    opened = open_session(client)
    with stream(client, str(opened["id"])) as first:
        read_until(first, b"ready")
        first.send_bytes(b"one\n")
        read_until(first, b"got:one")

    with stream(client, str(opened["id"])) as second:
        replay = read_until(second, b"got:one")
        assert b"ready" in replay
        second.send_bytes(b"two\n")
        read_until(second, b"got:two")


def test_a_terminal_that_has_ended_can_still_be_opened_for_its_last_output(client: TestClient) -> None:
    opened = open_session(client)
    with stream(client, str(opened["id"])) as live:
        read_until(live, b"ready")
        live.send_bytes(b"quit\n")
        read_exit(live)

    with stream(client, str(opened["id"])) as late:
        assert b"ready" in read_until(late, b"ready")
        assert read_exit(late) == {"type": "exit", "exit_code": 7}


def test_ending_a_terminal_tells_the_client_watching_it(client: TestClient) -> None:
    opened = open_session(client)
    with stream(client, str(opened["id"])) as ws:
        read_until(ws, b"ready")

        assert client.delete(f"{PREFIX}/sessions/{opened['id']}").status_code == 204

        assert read_exit(ws)["type"] == "exit"
    with stream(client, str(opened["id"])) as gone:
        assert closed_with(gone) == 4404


@pytest.mark.parametrize(
    "frame",
    [
        "not json",
        "[]",
        '{"type": "resize"}',
        '{"type": "resize", "columns": 0, "rows": 10}',
        '{"type": "resize", "columns": 5000, "rows": 10}',
        '{"type": "resize", "columns": "wide", "rows": 10}',
        '{"type": "title", "columns": 10, "rows": 10}',
    ],
)
def test_a_control_frame_that_is_not_a_valid_resize_closes_the_connection_and_not_the_terminal(
    client: TestClient, frame: str
) -> None:
    opened = open_session(client)

    with stream(client, str(opened["id"])) as ws:
        read_until(ws, b"ready")
        ws.send_text(frame)
        while (message := ws.receive())["type"] == "websocket.send":
            pass
        assert message["code"] == 1007

    with stream(client, str(opened["id"])) as again:
        again.send_bytes(b"still\n")
        read_until(again, b"got:still")


def test_a_page_of_another_origin_cannot_attach_to_a_terminal(client: TestClient, manager: TerminalManager) -> None:
    opened = open_session(client)

    with pytest.raises(WebSocketDisconnect) as refused:
        with client.websocket_connect(f"{PREFIX}/sessions/{opened['id']}/stream", headers={"origin": "https://evil.example"}):
            pass

    assert refused.value.code == 4003
    assert manager.get("alice", str(opened["id"])).attached == 0


# --- the stream, with a socket the test controls --------------------------------------------------------------------


class _Socket:
    """The socket of a browser as the stream handler sees it: the test types and leaves through it, and reads what the
    stream sent and how it closed."""

    def __init__(self) -> None:
        self.state = SimpleNamespace(user_id="alice")
        self.sent: list[bytes | str] = []
        self.closed_with: int | None = None
        self._incoming: asyncio.Queue[dict[str, object]] = asyncio.Queue()

    async def accept(self) -> None:
        return None

    async def receive(self) -> dict[str, object]:
        return await self._incoming.get()

    async def send_bytes(self, data: bytes) -> None:
        self.sent.append(data)

    async def send_text(self, data: str) -> None:
        self.sent.append(data)

    async def close(self, code: int = 1000, reason: str | None = None) -> None:
        self.closed_with = code

    def type(self, data: bytes) -> None:
        self._incoming.put_nowait({"type": "websocket.receive", "bytes": data})

    def leave(self) -> None:
        self._incoming.put_nowait({"type": "websocket.disconnect", "code": 1001})


async def test_the_replay_comes_first_then_the_output_then_the_exit_and_a_normal_close() -> None:
    attachment = Attachment(b"replay", limit=100)
    attachment.offer(b"live")
    attachment.end(4)
    socket = _Socket()

    await stream_module._send_output(cast(WebSocket, socket), attachment)

    assert socket.sent == [b"replay", b"live", json.dumps({"type": "exit", "exit_code": 4})]
    assert socket.closed_with == 1000


async def test_nothing_is_sent_for_an_empty_replay() -> None:
    attachment = Attachment(b"", limit=100)
    attachment.end(0)
    socket = _Socket()

    await stream_module._send_output(cast(WebSocket, socket), attachment)

    assert socket.sent == [json.dumps({"type": "exit", "exit_code": 0})]


async def test_a_client_that_fell_behind_is_closed_with_try_again_and_is_not_told_the_terminal_ended() -> None:
    attachment = Attachment(b"", limit=3)
    attachment.offer(b"1234")
    socket = _Socket()

    await stream_module._send_output(cast(WebSocket, socket), attachment)

    assert socket.closed_with == 1013
    assert socket.sent == []


async def test_a_client_that_leaves_ends_the_output_without_a_word() -> None:
    attachment = Attachment(b"", limit=100)
    attachment.close()
    socket = _Socket()

    await stream_module._send_output(cast(WebSocket, socket), attachment)

    assert socket.sent == []
    assert socket.closed_with is None


async def _allowed(_: object) -> bool:
    return True


@pytest.fixture
async def watched(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[tuple[TerminalSession, FakeTerminal]]:
    """A session of ``alice`` on a terminal the test drives by hand, behind the stream handler."""
    terminal = FakeTerminal()

    async def opener(argv: Sequence[str], *, cwd: Path, env: Mapping[str, str], size: TerminalSize) -> FakeTerminal:
        return terminal

    manager = TerminalManager(opener=opener)
    session = await manager.create(
        "alice",
        Launch(argv=("sh",), cwd=Path("/tmp"), env={}),
        kind=SessionKind.SHELL,
        size=TerminalSize(columns=80, rows=24),
    )
    monkeypatch.setattr(stream_module, "terminal_manager", lambda: manager)
    monkeypatch.setattr(stream_module, "verify_ws_origin", _allowed)
    monkeypatch.setattr(stream_module, "connection_unavailable", lambda ws: None)
    yield session, terminal
    await manager.close_all()


async def _connect(socket: _Socket, session: TerminalSession) -> asyncio.Task[None]:
    """Run the stream handler for ``socket`` until it is attached."""
    handling = asyncio.ensure_future(stream_module.stream_terminal(cast(WebSocket, socket), session.id))
    await wait_until(lambda: session.attached == 1)
    return handling


async def test_a_client_that_leaves_is_let_go_of_and_the_terminal_runs_on(
    watched: tuple[TerminalSession, FakeTerminal],
) -> None:
    session, terminal = watched
    socket = _Socket()
    handling = await _connect(socket, session)

    socket.leave()
    await asyncio.wait_for(handling, timeout=2)

    assert session.attached == 0
    assert session.exit_code is None
    assert terminal.close_calls == 0
    assert socket.closed_with == 1000


async def test_the_end_of_the_terminal_ends_the_wait_for_input_with_it(watched: tuple[TerminalSession, FakeTerminal]) -> None:
    session, terminal = watched
    socket = _Socket()
    handling = await _connect(socket, session)

    terminal.exit(3)
    await asyncio.wait_for(handling, timeout=2)
    await settle()

    assert socket.sent == [json.dumps({"type": "exit", "exit_code": 3})]
    assert session.attached == 0
    assert [task for task in asyncio.all_tasks() if task.get_name().startswith("terminal-receive-")] == []


async def test_a_key_typed_as_the_process_ends_does_not_cost_the_client_the_rest_of_its_output(
    watched: tuple[TerminalSession, FakeTerminal],
) -> None:
    session, terminal = watched
    socket = _Socket()
    handling = await _connect(socket, session)

    # The process has ended when the key arrives, before the session has read the last of what it wrote.
    socket.type(b"x")
    terminal.emit(b"tail")
    terminal.exit(2)
    await asyncio.wait_for(handling, timeout=2)

    assert socket.sent == [b"tail", json.dumps({"type": "exit", "exit_code": 2})]
    assert socket.closed_with == 1000
