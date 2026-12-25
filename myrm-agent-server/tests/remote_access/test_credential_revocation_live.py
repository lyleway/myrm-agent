"""Revoking a credential over real sockets: the real login, the real middleware chain and the real handlers.

``tests/middleware/test_revocation_guard.py`` sets up every ordering by hand at the ASGI level. Here nothing is stood in for: a
browser signs in and opens the workspace event stream, the agent attach stream, a terminal and a voice socket; a paired phone opens
the speech socket with a ticket; then the password changes (or password protection is turned on) through the real route, and what the
clients see is what a user would. Clients that stop reading are real too: the server writes until the kernel refuses more.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import time
from collections.abc import AsyncIterator, Callable, Iterator
from dataclasses import dataclass
from typing import TypedDict
from unittest.mock import AsyncMock

import httpx
import pytest
import websockets
from fastapi import APIRouter, FastAPI, WebSocket
from fastapi.responses import StreamingResponse
from myrm_agent_harness.core.features import _reset_for_testing
from starlette.types import ASGIApp, Receive, Scope, Send
from websockets.asyncio.client import ClientConnection
from websockets.exceptions import ConnectionClosed, InvalidStatus

from app.api.agents.general_agent.active_sessions import router as attach_router
from app.api.stt.ws_stream import router as stt_ws_router
from app.api.terminal import router as terminal_router
from app.api.voice.ws_session import router as voice_ws_router
from app.api.webui.auth_routes import router as webui_auth_router
from app.api.workspace.router import router as workspace_router
from app.core.security.auth.connection_registry import CredentialClass, connection_registry
from app.remote_access.pairing import MOBILE_WS_PURPOSE, create_pairing_token
from app.server.middlewares import register_middlewares
from app.services.agent.streaming_support.multiplexer import WorkspaceMultiplexer
from app.services.agent.streaming_support.stream_collector import ACTIVE_COLLECTORS, StreamContentCollector
from app.services.chat.chat_service import ChatService
from app.services.terminal.manager import TerminalManager
from app.services.webui.protection_store import set_password_protection_enabled
from app.services.webui.session import SESSION_COOKIE_NAME
from tests.support.feature_flags import seed_voice_interaction_flags
from tests.support.relay_rig import serve_asgi
from tests.support.sealed_phone import TUNNEL_HOST
from tests.support.terminal_api import PREFIX as TERMINAL_PREFIX
from tests.support.terminal_api import serve_terminals_from

# Each test takes a few seconds on real sockets; one that waits for a connection that never ends is reported after 60 s.
pytestmark = pytest.mark.timeout(60)

_PASSWORD = "Str0ng!Pass"  # the admin ``protected_webui`` creates
_NEW_PASSWORD = "An0ther!Pass"
_CHAT = "chat-live"
_REVOKED = 4401
_LAN_PEER = ("192.168.1.20", 50000)
_WAIT = 5.0
_BLOCK = os.urandom(65536)  # incompressible, so a few of these fill a socket buffer even where WebSockets deflate
_FLOODS = ("stream", "browser-socket", "phone-socket")
_FLOOD_CALLS = ("http /api/v1/flood/stream", "websocket /api/v1/flood/socket", "websocket /api/v1/ws/stt/flood")


@dataclass(eq=False)
class _EventStream:
    """An open event stream, read in the background so the test sees how it ends."""

    response: httpx.Response
    body: bytearray
    ended: asyncio.Event
    error: BaseException | None = None

    async def drain(self) -> None:
        try:
            async for chunk in self.response.aiter_raw():
                self.body.extend(chunk)
        except Exception as exc:
            self.error = exc
        finally:
            self.ended.set()


class _InFlight:
    """Wraps the served app and lists the connections whose ASGI call has not returned: for the server a connection is over only then."""

    def __init__(self, app: ASGIApp) -> None:
        self._app = app
        self.open: list[str] = []

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            await self._app(scope, receive, send)
            return
        label = f"{scope['type']} {scope['path']}"
        self.open.append(label)
        try:
            await self._app(scope, receive, send)
        finally:
            self.open.remove(label)

    async def until_only(self, calls: tuple[str, ...]) -> None:
        """Wait until the calls still open are exactly ``calls``; a request unwinds a few loop turns after its client has the response."""
        try:
            await _until(lambda: sorted(self.open) == sorted(calls))
        except TimeoutError:
            pytest.fail(f"calls still open: {sorted(self.open)}, expected: {sorted(calls)}")


class _Target(TypedDict, total=False):
    """Where a client connects when the URI names another host: a tunnel's hostname that is served from this port."""

    host: str
    port: int


class _Stack:
    """The server on a real loopback port, and the clients a browser and a phone are."""

    def __init__(
        self,
        app: FastAPI,
        port: int,
        manager: TerminalManager,
        records: list[logging.LogRecord],
        written: dict[str, int],
        in_flight: _InFlight,
    ) -> None:
        self.app = app
        self.port = port
        self.manager = manager
        self.records = records
        self.written = written
        self.in_flight = in_flight
        self.on_this_machine = httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=_WAIT)
        self.through_a_tunnel = httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", headers=TUNNEL_HOST, timeout=_WAIT)

    async def close(self) -> None:
        await self.on_this_machine.aclose()
        await self.through_a_tunnel.aclose()

    async def sign_in(self, password: str = _PASSWORD) -> str:
        response = await self.through_a_tunnel.post("/webui/auth/login", json={"username": "admin", "password": password})
        assert response.status_code == 200, response.text
        return response.cookies[SESSION_COOKIE_NAME]

    async def change_password(self, cookie: str | None = None) -> httpx.Response:
        response = await self.on_this_machine.post(
            "/webui/auth/change-password",
            json={"current_password": _PASSWORD, "new_password": _NEW_PASSWORD},
            headers=_cookie(cookie),
        )
        assert response.status_code == 200, response.text
        return response

    @contextlib.asynccontextmanager
    async def event_stream(
        self, path: str, cookie: str | None = None, *, client: httpx.AsyncClient | None = None
    ) -> AsyncIterator[_EventStream]:
        async with (client or self.through_a_tunnel).stream("GET", path, headers=_cookie(cookie)) as response:
            assert response.status_code == 200, await response.aread()
            stream = _EventStream(response, bytearray(), asyncio.Event())
            reader = asyncio.create_task(stream.drain())
            try:
                yield stream
            finally:
                reader.cancel()
                await asyncio.gather(reader, return_exceptions=True)

    @contextlib.asynccontextmanager
    async def socket(
        self, path: str, *, cookie: str | None = None, tunnel: bool = False, query: str = ""
    ) -> AsyncIterator[ClientConnection]:
        # Through a tunnel the address names the tunnel's host (that is what the Host header carries); the connection still goes to this port.
        uri = f"ws://abc.trycloudflare.com{path}{query}" if tunnel else f"ws://127.0.0.1:{self.port}{path}{query}"
        target: _Target = {"host": "127.0.0.1", "port": self.port} if tunnel else {}
        async with websockets.connect(uri, additional_headers=_cookie(cookie), open_timeout=_WAIT, **target) as connection:
            yield connection

    async def open_terminal(self, cookie: str) -> str:
        response = await self.on_this_machine.post(f"{TERMINAL_PREFIX}/sessions", json={}, headers=_cookie(cookie))
        assert response.status_code == 201, response.text
        return str(response.json()["id"])


def _cookie(value: str | None) -> dict[str, str]:
    return {} if value is None else {"Cookie": f"{SESSION_COOKIE_NAME}={value}"}


async def _until(condition: Callable[[], bool], seconds: float = _WAIT) -> None:
    async with asyncio.timeout(seconds):
        while not condition():
            await asyncio.sleep(0.005)


async def _closed_with(connection: ClientConnection, within: float = 3.0) -> int:
    """Read until the socket is closed and return the code the server closed it with."""
    with contextlib.suppress(ConnectionClosed):
        async with asyncio.timeout(within):
            while True:
                await connection.recv()
    assert connection.close_code is not None
    return connection.close_code


async def _read_until(connection: ClientConnection, marker: bytes) -> None:
    seen = b""
    async with asyncio.timeout(_WAIT):
        while marker not in seen:
            frame = await connection.recv()
            if isinstance(frame, bytes):
                seen += frame


async def _flood_socket(websocket: WebSocket, written: dict[str, int], name: str) -> None:
    await websocket.accept()
    while True:
        written[name] += 1
        await websocket.send_bytes(_BLOCK)


def _flood_router(written: dict[str, int]) -> APIRouter:
    """Routes that write until their peer stops reading; ``written`` counts the chunks each has handed to the server so far."""
    router = APIRouter()

    @router.get("/api/v1/flood/stream")
    async def stream() -> StreamingResponse:
        async def chunks() -> AsyncIterator[bytes]:
            while True:
                written["stream"] += 1
                yield _BLOCK

        return StreamingResponse(chunks(), media_type="text/event-stream")

    @router.websocket("/api/v1/flood/socket")
    async def browser_socket(websocket: WebSocket) -> None:
        await _flood_socket(websocket, written, "browser-socket")

    @router.websocket("/api/v1/ws/stt/flood")  # under the prefix a paired phone's ticket is good for
    async def phone_socket(websocket: WebSocket) -> None:
        await _flood_socket(websocket, written, "phone-socket")

    return router


async def _until_blocked(written: dict[str, int], quiet: float = 0.3) -> None:
    """Return once every flood has written and none has for ``quiet`` seconds: the server is stuck writing to all of them."""
    async with asyncio.timeout(2 * _WAIT):
        seen, since = dict(written), time.monotonic()
        while True:
            await asyncio.sleep(0.05)
            now = dict(written)
            if now != seen:
                seen, since = now, time.monotonic()
            elif all(now.values()) and time.monotonic() - since >= quiet:
                return


@pytest.fixture
def running_turn() -> Iterator[StreamContentCollector]:
    """A chat with a turn in progress, as the attach route sees one."""
    ACTIVE_COLLECTORS.clear()
    collector = StreamContentCollector(chat_id=_CHAT, sibling_group_id="revocation-live")
    collector.feed_event({"type": "message", "data": "hello"})
    yield collector
    collector.cleanup()
    ACTIVE_COLLECTORS.clear()


@pytest.fixture
async def stack(protected_webui: None, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[_Stack]:
    manager = TerminalManager(max_running_per_user=3, detached_ttl_seconds=120.0, exited_retention_seconds=120.0)
    serve_terminals_from(manager, monkeypatch)
    monkeypatch.setattr(
        ChatService, "get_chat_metadata", AsyncMock(side_effect=lambda chat_id, **_kwargs: object() if chat_id == _CHAT else None)
    )
    seed_voice_interaction_flags()
    # Statuses published while nobody listened replay into each stream; one cut mid-replay is freed only by the GC: start clean.
    monkeypatch.setattr(WorkspaceMultiplexer, "_instance", WorkspaceMultiplexer())

    app = FastAPI()
    app.include_router(webui_auth_router, prefix="/webui")
    app.include_router(workspace_router, prefix="/api/v1/workspace")
    app.include_router(attach_router, prefix="/api/v1/agents")
    app.include_router(terminal_router, prefix=TERMINAL_PREFIX)
    app.include_router(stt_ws_router, prefix="/api/v1/ws/stt")
    app.include_router(voice_ws_router, prefix="/api/v1/ws/voice")
    written: dict[str, int] = {name: 0 for name in _FLOODS}
    app.include_router(_flood_router(written))
    register_middlewares(app)
    in_flight = _InFlight(app)

    records: list[logging.LogRecord] = []

    class _Collect(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            records.append(record)

    collector = _Collect(level=logging.WARNING)
    # The registry is process-wide: whatever an earlier test left in it belongs to a server that no longer exists.
    await connection_registry.revoke(tuple(CredentialClass))
    async with serve_asgi(in_flight) as port:
        # Attached after the server is up: building uvicorn's config resets the handlers of its own loggers.
        loggers = [logging.getLogger(), logging.getLogger("uvicorn.error")]
        for logger in loggers:
            logger.addHandler(collector)
        live = _Stack(app, port, manager, records, written, in_flight)
        try:
            yield live
        finally:
            await live.close()
            for logger in loggers:
                logger.removeHandler(collector)
    await manager.close_all()
    _reset_for_testing()


async def test_changing_the_password_cuts_every_live_stream_of_a_signed_in_browser_and_only_those(
    stack: _Stack, running_turn: StreamContentCollector
) -> None:
    cookie = await stack.sign_in()
    session_id = await stack.open_terminal(cookie)
    subscribers = WorkspaceMultiplexer.get()._subscribers  # noqa: SLF001 - the stream's subscription is what must be released
    turn = asyncio.create_task(asyncio.sleep(3600))  # the agent turn runs in its own task, on no transport
    try:
        async with (
            stack.event_stream("/api/v1/workspace/stream", cookie) as workspace,
            stack.event_stream(f"/api/v1/agents/chat/{_CHAT}/attach", cookie) as attach,
            stack.socket(f"{TERMINAL_PREFIX}/sessions/{session_id}/stream", cookie=cookie) as terminal,
            stack.socket("/api/v1/ws/voice/session", cookie=cookie) as voice,
        ):
            await _until(lambda: connection_registry.live_count() == 4 and len(subscribers) == 1)
            await _read_until(terminal, b"ready")
            assert running_turn.has_subscribers
            logged_before = len(stack.records)
            started = time.monotonic()

            changed = await stack.change_password(cookie)  # the caller's own request is an ordinary one and is not cut

            assert await _closed_with(terminal) == _REVOKED
            assert await _closed_with(voice) == _REVOKED
            for stream in (workspace, attach):
                await asyncio.wait_for(stream.ended.wait(), 2.0)
                assert stream.error is None, "an event stream ends with its final chunk, not with a reset"
            assert time.monotonic() - started < 2.0
            assert len(stack.records) == logged_before, [record.getMessage() for record in stack.records[logged_before:]]

            # The handlers behind the cut streams finish: the attach route notices within its poll, the workspace stream at its next event.
            await _until(lambda: not running_turn.has_subscribers, seconds=_WAIT)
            WorkspaceMultiplexer.get().publish_session_status(_CHAT, "idle")
            await _until(lambda: not subscribers)
            assert connection_registry.live_count() == 0

            # Only the transport was cut: the turn and the terminal carry on, and the new sign-in reaches both again.
            new_cookie = changed.cookies[SESSION_COOKIE_NAME]
            assert not turn.done() and ACTIVE_COLLECTORS.get(_CHAT) is running_turn
            sessions = (await stack.on_this_machine.get(f"{TERMINAL_PREFIX}/sessions", headers=_cookie(new_cookie))).json()
            assert [(item["id"], item["exit_code"]) for item in sessions] == [(session_id, None)]
            async with stack.socket(f"{TERMINAL_PREFIX}/sessions/{session_id}/stream", cookie=new_cookie) as again:
                await _read_until(again, b"ready")
            assert (await stack.through_a_tunnel.get("/api/v1/workspace/stream", headers=_cookie(cookie))).status_code == 401
            async with stack.event_stream("/api/v1/workspace/stream", new_cookie) as reopened:
                assert not reopened.ended.is_set()
    finally:
        turn.cancel()


async def test_changing_the_password_cuts_the_speech_socket_of_a_paired_phone_and_only_a_new_ticket_opens_it_again(
    stack: _Stack,
) -> None:
    old_ticket = create_pairing_token(chat_id=_CHAT, purpose=MOBILE_WS_PURPOSE)
    async with stack.socket("/api/v1/ws/stt/stream", tunnel=True, query=f"?ticket={old_ticket}") as phone:
        await _until(lambda: connection_registry.live_count() == 1)
        logged_before = len(stack.records)

        await stack.change_password()

        assert await _closed_with(phone) == _REVOKED
        assert len(stack.records) == logged_before, [record.getMessage() for record in stack.records[logged_before:]]

    with pytest.raises(InvalidStatus) as refused:
        async with stack.socket("/api/v1/ws/stt/stream", tunnel=True, query=f"?ticket={old_ticket}"):
            pass
    assert refused.value.response.status_code == 403
    fresh_ticket = create_pairing_token(chat_id=_CHAT, purpose=MOBILE_WS_PURPOSE)
    async with stack.socket("/api/v1/ws/stt/stream", tunnel=True, query=f"?ticket={fresh_ticket}"):
        await _until(lambda: connection_registry.live_count() == 1)


async def test_turning_protection_on_cuts_the_streams_of_people_who_were_let_in_without_a_password(
    stack: _Stack, running_turn: StreamContentCollector
) -> None:
    """A tablet on the LAN needs no password while protection is off; switching it on ends what that tablet was admitted to."""
    set_password_protection_enabled(False)
    lan = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=stack.app, client=_LAN_PEER), base_url="http://192.168.1.10", timeout=_WAIT
    )
    async with lan, stack.event_stream(f"/api/v1/agents/chat/{_CHAT}/attach", client=stack.on_this_machine) as on_this_machine:
        tablet = asyncio.create_task(lan.get(f"/api/v1/agents/chat/{_CHAT}/attach"))
        await _until(
            lambda: connection_registry.live_count() == 1
        )  # the stream on this machine is not revocable, the tablet's is

        switched = await stack.on_this_machine.put("/webui/auth/protection", json={"require_password": True})

        assert switched.status_code == 200
        answer = await asyncio.wait_for(tablet, 3.0)
        assert answer.status_code == 200
        await asyncio.sleep(0.3)
        assert not on_this_machine.ended.is_set(), "a peer on this machine keeps its stream"
        assert (await lan.get(f"/api/v1/agents/chat/{_CHAT}/attach")).status_code == 401


async def test_turning_protection_off_closes_nothing(stack: _Stack, running_turn: StreamContentCollector) -> None:
    cookie = await stack.sign_in()
    session_id = await stack.open_terminal(cookie)
    async with (
        stack.event_stream(f"/api/v1/agents/chat/{_CHAT}/attach", cookie) as attach,
        stack.socket(f"{TERMINAL_PREFIX}/sessions/{session_id}/stream", cookie=cookie) as terminal,
    ):
        await _until(lambda: connection_registry.live_count() == 2)

        response = await stack.on_this_machine.post("/webui/auth/disable-protection", json={"password": _PASSWORD})

        assert response.status_code == 200
        await asyncio.sleep(0.4)
        assert connection_registry.live_count() == 2
        assert not attach.ended.is_set()
        with pytest.raises(TimeoutError):
            await _closed_with(terminal, within=0.2)


async def test_a_burst_of_streams_is_cut_together_within_the_bound(stack: _Stack) -> None:
    cookie = await stack.sign_in()
    async with contextlib.AsyncExitStack() as opened:
        streams = [await opened.enter_async_context(stack.event_stream("/api/v1/workspace/stream", cookie)) for _ in range(40)]
        await _until(lambda: connection_registry.live_count() == 40)
        started = time.monotonic()

        await stack.change_password(cookie)

        for stream in streams:
            await asyncio.wait_for(stream.ended.wait(), 2.0)
            assert stream.error is None
        assert time.monotonic() - started < 2.0
        assert connection_registry.live_count() == 0


@pytest.mark.parametrize("peers_disappear", [False, True], ids=["peers read again", "peers disappear"])
async def test_clients_that_stop_reading_hold_the_password_change_for_the_bound_only_and_every_connection_still_ends(
    stack: _Stack, peers_disappear: bool
) -> None:
    """What the bound exists for: peers whose sockets are full cannot be told anything, yet the change must return.

    The connections then end either way: the peers read again and are told, or they are gone and the closes fail. In both the
    server's call for every connection returns, so nothing keeps waiting for a close that can no longer go out.
    """
    cookie = await stack.sign_in()
    ticket = create_pairing_token(chat_id=_CHAT, purpose=MOBILE_WS_PURPOSE)
    async with (
        stack.through_a_tunnel.stream("GET", "/api/v1/flood/stream", headers=_cookie(cookie)) as events,
        stack.socket("/api/v1/flood/socket", cookie=cookie) as browser,
        stack.socket("/api/v1/ws/stt/flood", tunnel=True, query=f"?ticket={ticket}") as phone,
    ):
        assert events.status_code == 200
        await _until(lambda: connection_registry.live_count() == 3)
        await _until_blocked(stack.written)  # none of the three reads: the server is stuck writing to all of them
        logged_before = len(stack.records)

        started = time.monotonic()
        changing = asyncio.create_task(stack.change_password(cookie))
        await _until(lambda: connection_registry.live_count() == 0)
        # The old session is dead as soon as the closes are pending, not once they finish.
        assert (await stack.through_a_tunnel.get("/api/v1/workspace/stream", headers=_cookie(cookie))).status_code == 401
        assert not changing.done()
        await changing
        held = time.monotonic() - started
        assert 0.9 <= held < 3.0, f"the change returned after {held:.2f} s; the bound is 1 s"
        await stack.in_flight.until_only(_FLOOD_CALLS)  # the calls whose close is still pending have not returned

        if peers_disappear:
            for peer in (browser, phone):
                peer.transport.abort()  # the connection is reset, as when a phone loses its network or a tab is killed
            await events.aclose()
        else:
            # Reading resumes: what was queued ahead of the close arrives first, then each peer is told.
            await asyncio.wait_for(events.aread(), _WAIT)
            assert await _closed_with(browser, within=_WAIT) == _REVOKED
            assert await _closed_with(phone, within=_WAIT) == _REVOKED
        await stack.in_flight.until_only(())

    written = dict(stack.written)
    await asyncio.sleep(0.3)
    assert stack.written == written, "the routes keep writing after their connection was cut"
    assert connection_registry.live_count() == 0
    assert [record.getMessage() for record in stack.records[logged_before:]] == [
        "3 revoked connection(s) were still closing after 1 s; each finishes once its peer reads or disconnects"
    ]
    assert stack.records[-1].exc_info is None
