"""[INPUT]
- myrm-agent-relay (POS: the real relay package, importable from the monorepo checkout)
- app.remote_access.relay (POS: the daemon connector under test)

[OUTPUT]
- serve_asgi: an ASGI app on a real loopback socket
- real_relay: the real relay application on a loopback socket
- RecordingTap: a TCP proxy that keeps every byte crossing it
- FakeRelay: a relay the test scripts frame by frame, to drive the connector
- WebUI: a recording stand-in for the local WebUI the connector calls
- relay_open / relay_data / relay_end / relay_reset / relay_credit: frames the way the relay sends them
- linked: a running connector against a relay and a WebUI, with its status reports collected

[POS]
Test-only rig. Nothing fakes a transport: sockets are real loopback sockets, so cancellation, backpressure and header
parsing are the real ones. ``FakeRelay`` is for tests that need to control exactly what the relay does; the end-to-end
test uses the real relay instead and puts ``RecordingTap`` in front of it.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import sys
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from http import HTTPStatus
from pathlib import Path

import uvicorn
from starlette.types import ASGIApp, Receive, Scope, Send
from websockets.asyncio.server import ServerConnection, serve
from websockets.datastructures import Headers as WebSocketHeaders
from websockets.exceptions import ConnectionClosed
from websockets.http11 import Request, Response
from websockets.typing import Subprotocol

_RELAY_SRC = Path(__file__).resolve().parents[3] / "myrm-agent-relay" / "src"
if str(_RELAY_SRC) not in sys.path:
    sys.path.insert(0, str(_RELAY_SRC))

from myrm_agent_relay import protocol as wire  # noqa: E402 - needs the path above

from app.remote_access.relay.config import RelaySettings  # noqa: E402
from app.remote_access.relay.connector import Backoff, Connector, LinkState  # noqa: E402
from app.remote_access.relay.protocol import MAX_MESSAGE_BYTES, SUBPROTOCOL  # noqa: E402
from app.remote_access.relay.upstream import Upstream  # noqa: E402

TOKEN = "t" * 32
STEP_SECONDS = 5.0


@contextlib.asynccontextmanager
async def serve_asgi(app: ASGIApp, *, lifespan: str = "off", **config: object) -> AsyncIterator[int]:
    """Run ``app`` on a free loopback port and yield the port."""
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error", access_log=False, lifespan=lifespan, **config)  # type: ignore[arg-type]
    )
    task = asyncio.create_task(server.serve())
    while not server.started:
        if task.done():
            task.result()
        await asyncio.sleep(0.01)
    port = server.servers[0].sockets[0].getsockname()[1]
    try:
        yield port
    finally:
        server.should_exit = True
        await asyncio.wait_for(task, STEP_SECONDS)


@contextlib.asynccontextmanager
async def real_relay(**overrides: object) -> AsyncIterator[int]:
    """The real relay application on a free loopback port, accepting ``TOKEN``; yields the port."""
    from myrm_agent_relay.asgi import RelayApp
    from myrm_agent_relay.config import RelayConfig

    config = RelayConfig(tokens=(TOKEN,), host="127.0.0.1", **overrides)  # type: ignore[arg-type]
    async with serve_asgi(RelayApp(config), lifespan="on", ws_max_size=MAX_MESSAGE_BYTES, ws_ping_interval=None) as port:
        yield port


class RecordingTap:
    """A TCP proxy that keeps every byte crossing it: what someone watching the wire in front of the relay would see."""

    def __init__(self, target_port: int) -> None:
        self._target_port = target_port
        self._server: asyncio.Server | None = None
        self._pipes: set[asyncio.Task[None]] = set()
        self.captured = bytearray()
        self.port = 0

    async def __aenter__(self) -> RecordingTap:
        self._server = await asyncio.start_server(self._accept, "127.0.0.1", 0)
        self.port = self._server.sockets[0].getsockname()[1]
        return self

    async def __aexit__(self, *_exc: object) -> None:
        assert self._server is not None
        self._server.close()
        for pipe in list(self._pipes):
            pipe.cancel()
        await asyncio.gather(*self._pipes, return_exceptions=True)
        await self._server.wait_closed()

    async def _accept(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        upstream_reader, upstream_writer = await asyncio.open_connection("127.0.0.1", self._target_port)
        for source, sink in ((reader, upstream_writer), (upstream_reader, writer)):
            pipe = asyncio.create_task(self._pipe(source, sink))
            self._pipes.add(pipe)
            pipe.add_done_callback(self._pipes.discard)

    async def _pipe(self, source: asyncio.StreamReader, sink: asyncio.StreamWriter) -> None:
        try:
            while data := await source.read(65536):
                self.captured += data
                sink.write(data)
                await sink.drain()
        except (ConnectionError, asyncio.IncompleteReadError):
            pass
        finally:
            sink.close()


@dataclass(slots=True)
class Handshake:
    path: str
    headers: WebSocketHeaders


@dataclass(slots=True)
class FakeRelay:
    """A relay under the test's control: it accepts or refuses daemons and sends the frames the test tells it to."""

    reject_status: HTTPStatus | None = None
    handshakes: list[Handshake] = field(default_factory=list)
    frames: asyncio.Queue[wire.Frame] = field(default_factory=asyncio.Queue)
    _sockets: asyncio.Queue[ServerConnection] = field(default_factory=asyncio.Queue)
    _closed: list[asyncio.Event] = field(default_factory=list)
    _server: object | None = None
    port: int = 0
    current: ServerConnection | None = None

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def _process(self, _connection: ServerConnection, request: Request) -> Response | None:
        self.handshakes.append(Handshake(request.path, request.headers))
        if self.reject_status is not None:
            return Response(self.reject_status.value, self.reject_status.phrase, WebSocketHeaders(), b"refused\n")
        return None

    async def _serve(self, socket: ServerConnection) -> None:
        self.current = socket
        closed = asyncio.Event()
        self._closed.append(closed)
        await self._sockets.put(socket)
        try:
            with contextlib.suppress(ConnectionClosed):
                async for raw in socket:
                    assert isinstance(raw, bytes)
                    await self.frames.put(wire.decode(raw))
        finally:
            closed.set()

    async def __aenter__(self) -> FakeRelay:
        server = await serve(
            self._serve,
            "127.0.0.1",
            0,
            subprotocols=[Subprotocol(SUBPROTOCOL)],
            process_request=self._process,
            max_size=MAX_MESSAGE_BYTES,
            ping_interval=None,
            compression=None,
        )
        self._server = server
        self.port = server.sockets[0].getsockname()[1]
        return self

    async def __aexit__(self, *_exc: object) -> None:
        server = self._server
        assert server is not None
        server.close()  # type: ignore[attr-defined]
        await server.wait_closed()  # type: ignore[attr-defined]

    async def connection(self) -> ServerConnection:
        """The next daemon socket that connected."""
        return await asyncio.wait_for(self._sockets.get(), STEP_SECONDS)

    async def handshaken(self, count: int) -> None:
        """Wait until the daemon has tried to connect ``count`` times, whether or not the relay let it in."""
        async with asyncio.timeout(STEP_SECONDS):
            while len(self.handshakes) < count:
                await asyncio.sleep(0.01)

    async def next_frame(self) -> wire.Frame:
        return await asyncio.wait_for(self.frames.get(), STEP_SECONDS)

    async def frame_of(self, kind: wire.Kind, stream: int | None = None) -> wire.Frame:
        """The next frame of ``kind`` (for ``stream`` when given), skipping credit and other frames."""
        while True:
            frame = await self.next_frame()
            if frame.kind is kind and (stream is None or frame.stream == stream):
                return frame

    async def send(self, frame: wire.Frame) -> None:
        assert self.current is not None
        await self.current.send(wire.encode(frame))

    async def closed(self, index: int = -1) -> None:
        await asyncio.wait_for(self._closed[index].wait(), STEP_SECONDS)


def relay_open(
    stream: int,
    target: str,
    *,
    method: str = "GET",
    headers: list[tuple[str, str]] | None = None,
    peer: str = "203.0.113.9",
) -> wire.Frame:
    request = wire.OpenRequest(method, target, headers or [], peer)
    return wire.Frame(wire.Kind.OPEN, stream, wire.encode_open(request))


def relay_data(stream: int, payload: bytes) -> wire.Frame:
    return wire.Frame(wire.Kind.DATA, stream, payload)


def relay_end(stream: int) -> wire.Frame:
    return wire.Frame(wire.Kind.END, stream)


def relay_credit(stream: int, amount: int) -> wire.Frame:
    return wire.Frame(wire.Kind.CREDIT, stream, wire.encode_credit(amount))


def relay_reset(stream: int, code: wire.ResetCode = wire.ResetCode.CANCELLED, message: str = "") -> wire.Frame:
    return wire.Frame(wire.Kind.RESET, stream, wire.encode_reset(wire.Reset(code, message)))


DEVICE_ID = "d" * 22
FAST_BACKOFF = Backoff(initial=0.01, maximum=0.05, stable_after=0.3, jitter=0.0)


@dataclass(slots=True)
class Link:
    task: asyncio.Task[None]
    reports: list[tuple[LinkState, str]]

    async def reached(self, state: LinkState, reason: str = "") -> None:
        """Wait until the connector has reported ``state`` (with ``reason`` in its text when given)."""
        async with asyncio.timeout(STEP_SECONDS):
            while not any(s is state and reason in text for s, text in self.reports):
                await asyncio.sleep(0.01)


@contextlib.asynccontextmanager
async def linked(
    relay_url: str,
    webui_port: int,
    *,
    token: str = TOKEN,
    backoff: Backoff = FAST_BACKOFF,
) -> AsyncIterator[Link]:
    """A connector pointed at ``relay_url`` that calls the WebUI on ``webui_port``; it is stopped on exit."""
    settings = RelaySettings(base_url=relay_url, token=token, device_id=DEVICE_ID, enabled=True)
    upstream = Upstream(f"http://127.0.0.1:{webui_port}")
    reports: list[tuple[LinkState, str]] = []
    connector = Connector(settings, upstream, lambda state, text: reports.append((state, text)), backoff=backoff)
    task = asyncio.create_task(connector.run())
    try:
        yield Link(task, reports)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await upstream.close()


Handler = Callable[[Scope, Receive, Send], Awaitable[None]]


@dataclass(slots=True)
class Seen:
    method: str
    target: str
    headers: dict[str, str]
    body: bytes


@dataclass(slots=True)
class WebUI:
    """A local WebUI stand-in: records what it was asked and answers from per-path handlers."""

    handlers: dict[str, Handler] = field(default_factory=dict)
    seen: list[Seen] = field(default_factory=list)
    port: int = 0

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            return
        body = bytearray()
        handler = self.handlers.get(scope["path"], self._default)
        headers = {name.decode("latin-1"): value.decode("latin-1") for name, value in scope["headers"]}
        query = scope["query_string"].decode("latin-1")
        target = scope["raw_path"].decode("latin-1") + (f"?{query}" if query else "")
        self.seen.append(Seen(scope["method"], target, headers, b""))
        original_receive = receive

        async def recording_receive() -> dict[str, object]:
            message = await original_receive()
            if message["type"] == "http.request":
                body.extend(message.get("body", b""))
                self.seen[-1].body = bytes(body)
            return message

        await handler(scope, recording_receive, send)  # type: ignore[arg-type]

    @staticmethod
    async def _default(_scope: Scope, _receive: Receive, send: Send) -> None:
        await reply(send, 200, b"ok", [(b"content-type", b"text/plain")])


async def reply(send: Send, status: int, body: bytes, headers: list[tuple[bytes, bytes]] | None = None) -> None:
    await send({"type": "http.response.start", "status": status, "headers": headers or []})
    await send({"type": "http.response.body", "body": body})


async def read_body(receive: Receive) -> bytes:
    body = bytearray()
    while True:
        message = await receive()
        if message["type"] != "http.request":
            return bytes(body)
        body.extend(message.get("body", b""))
        if not message.get("more_body"):
            return bytes(body)


async def echo_headers(scope: Scope, _receive: Receive, send: Send) -> None:
    seen = {name.decode("latin-1"): value.decode("latin-1") for name, value in scope["headers"]}
    await reply(send, 200, json.dumps(seen).encode(), [(b"content-type", b"application/json")])
