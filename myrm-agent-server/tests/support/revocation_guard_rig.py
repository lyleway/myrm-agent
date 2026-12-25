"""ASGI rig for the revocation guard's unit tests: the server side of a connection, a handler that opens one, and the guard started around it.

[INPUT]
- app.middleware.revocation_guard::RevocationGuardMiddleware (POS: the guard the rig runs a handler behind)
- app.core.security.auth.connection_registry (POS: the registry the guard registers connections in, and the credential classes)

[OUTPUT]
- Wire: the server side of one connection; records every message it is asked to write, and holds writes back like a peer that stopped reading
- Handler: a handler that opens a WebSocket or an event stream, waits to be told to write, and records how that write ended
- start: runs the guard around a handler as a task
- within, until, opened_or_ended: bounded waits
- IDENTITIES, CLOSE_OF, EVENT_STREAM, KINDS: what the auth middlewares leave in the scope for each credential class, and what a revoked connection is closed with

[POS]
Server pytest-only helper. A test sets the order of open, revoke and close exactly by holding the server's writes back, instead of
racing a real socket; the same behaviour over a real socket and the real middleware chain is in
``tests/remote_access/test_credential_revocation_live.py``.
"""

from __future__ import annotations

import asyncio
import itertools
from collections.abc import Callable, Mapping
from typing import Literal

from starlette.requests import ClientDisconnect
from starlette.types import ASGIApp, Message, Receive, Scope, Send
from starlette.websockets import WebSocketDisconnect

from app.core.security.auth.connection_registry import ConnectionRegistry, CredentialClass
from app.middleware.revocation_guard import RevocationGuardMiddleware

BROWSER, PAIR, OPEN_NETWORK = CredentialClass.BROWSER, CredentialClass.PAIR, CredentialClass.OPEN_NETWORK

Kind = Literal["websocket", "stream"]
KINDS: tuple[Kind, ...] = ("websocket", "stream")

# What the auth middlewares leave in ``scope["state"]`` for a request that was admitted on each class of credential.
IDENTITIES: dict[CredentialClass, dict[str, str]] = {
    BROWSER: {"auth_source": "webui_session", "admission_path": "public_ingress"},
    PAIR: {"auth_source": "pair_token", "admission_path": "public_ingress"},
    OPEN_NETWORK: {"auth_source": "loopback", "admission_path": "lan_direct"},
}
EVENT_STREAM = b"text/event-stream; charset=utf-8"

# 4401 is the code a client sees for a revoked credential (the application range, 401 in spirit): it is part of the contract.
CLOSE_OF: dict[Kind, Message] = {
    "websocket": {"type": "websocket.close", "code": 4401, "reason": "Credential revoked"},
    "stream": {"type": "http.response.body", "body": b"", "more_body": False},
}


async def no_receive() -> Message:
    raise AssertionError("the guard must leave receive to the server")


class Wire:
    """The server side of one connection: records every message it is asked to write; ``stall`` holds writes back like a peer that stopped reading."""

    def __init__(self, delay: Callable[[], float] | None = None) -> None:
        self.sent: list[Message] = []
        self._gate: asyncio.Event | None = None
        self._peer_gone = False
        self._delay = delay

    def stall(self) -> None:
        self._gate = asyncio.Event()

    def resume(self) -> None:
        assert self._gate is not None
        self._gate.set()

    def disconnect(self) -> None:
        """The peer goes away while writes are held back: each of them fails the way a server's ``send`` does."""
        self._peer_gone = True
        self.resume()

    @property
    def types(self) -> list[str]:
        return [message["type"] for message in self.sent]

    async def send(self, message: Message) -> None:
        if self._delay is not None:
            await asyncio.sleep(self._delay())
        if self._gate is not None:
            await self._gate.wait()
        if self._peer_gone:
            raise OSError("peer is gone")
        self.sent.append(message)


class Handler:
    """A handler that opens its connection, waits to be told to write, and records how that write ended."""

    def __init__(
        self,
        kind: Kind,
        *,
        content_type: bytes | None = EVENT_STREAM,
        before_open: asyncio.Event | None = None,
        raises: Exception | None = None,
        order: itertools.count[int] | None = None,
    ) -> None:
        self.kind = kind
        self._content_type = content_type
        self._before_open = before_open
        self._raises = raises
        self._order = order
        self.entered = asyncio.Event()
        self.entered_order = -1
        self.opened = asyncio.Event()
        self.write_now = asyncio.Event()
        self.write_done = asyncio.Event()
        self.write_error: BaseException | None = None
        self.open_error: BaseException | None = None
        self.receive_given: Receive | None = None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        self.receive_given = receive
        if self._order is not None:
            self.entered_order = next(self._order)
        self.entered.set()
        if self._before_open is not None:
            await self._before_open.wait()
        try:
            await send(self._opening())
        except OSError as exc:
            self.open_error = exc
            raise
        self.opened.set()
        await self.write_now.wait()
        try:
            if self._raises is not None:
                raise self._raises
            await send(self._chunk())
        except OSError as exc:
            self.write_error = exc
            raise (WebSocketDisconnect(1006) if self.kind == "websocket" else ClientDisconnect()) from exc
        finally:
            self.write_done.set()

    def _opening(self) -> Message:
        if self.kind == "websocket":
            return {"type": "websocket.accept"}
        headers = [(b"cache-control", b"no-store")]
        if self._content_type is not None:
            headers.append((b"content-type", self._content_type))
        return {"type": "http.response.start", "status": 200, "headers": headers}

    def _chunk(self) -> Message:
        if self.kind == "websocket":
            return {"type": "websocket.send", "text": "tick"}
        return {"type": "http.response.body", "body": b"data: tick\n\n", "more_body": True}


def start(
    registry: ConnectionRegistry, handler: ASGIApp, wire: Wire, identity: Mapping[str, str] | None, kind: Kind
) -> asyncio.Task[None]:
    scope: Scope = {
        "type": "websocket" if kind == "websocket" else "http",
        "path": "/probe",
        "headers": [],
        "state": dict(identity or {}),
    }
    return asyncio.create_task(RevocationGuardMiddleware(handler, registry)(scope, no_receive, wire.send))


async def within(event: asyncio.Event, seconds: float = 2.0) -> None:
    await asyncio.wait_for(event.wait(), seconds)


async def until(condition: Callable[[], bool], seconds: float = 2.0) -> None:
    async with asyncio.timeout(seconds):
        while not condition():
            await asyncio.sleep(0.001)


async def opened_or_ended(handler: Handler, task: asyncio.Task[None]) -> None:
    """Wait until the handler's opening message went out, or the connection ended without one (refused, or revoked while opening)."""
    await until(lambda: handler.opened.is_set() or task.done())
