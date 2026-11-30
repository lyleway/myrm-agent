"""Test rig: the relay on a real socket, a scripted daemon, and helpers to talk to both.

[POS]
Nothing here fakes the relay's transport: requests and sockets go through uvicorn on loopback, so disconnect
handling, backpressure and header parsing are the real ones. The daemon is a ``websockets`` client that speaks the
frame protocol by hand, which lets a test decide exactly when it answers, how much, and whether it obeys credit.
"""

from __future__ import annotations

import asyncio
import contextlib
import secrets
from collections.abc import AsyncIterator
from dataclasses import dataclass, field

import httpx
import uvicorn
from websockets.asyncio.client import ClientConnection, connect

from myrm_agent_relay.asgi import RelayApp
from myrm_agent_relay.config import RelayConfig
from myrm_agent_relay.edge import ROUTING_COOKIE
from myrm_agent_relay.protocol import (
    MAX_MESSAGE_BYTES,
    SUBPROTOCOL,
    Frame,
    Kind,
    OpenRequest,
    Reset,
    ResponseHead,
    decode,
    encode,
    encode_credit,
    encode_head,
    encode_reset,
    parse_credit,
    parse_open,
    parse_reset,
)

TOKEN = "t" * 32
STEP_SECONDS = 5.0


def new_device_id() -> str:
    return secrets.token_urlsafe(16)


@dataclass(slots=True)
class RunningRelay:
    app: RelayApp
    port: int

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    @property
    def daemon_url(self) -> str:
        return f"ws://127.0.0.1:{self.port}/v1/daemon"


@contextlib.asynccontextmanager
async def running_relay(**overrides: object) -> AsyncIterator[RunningRelay]:
    config = RelayConfig(tokens=(TOKEN,), host="127.0.0.1", **overrides)  # type: ignore[arg-type]
    app = RelayApp(config)
    server = uvicorn.Server(
        uvicorn.Config(
            app,
            host="127.0.0.1",
            port=0,
            log_level="error",
            access_log=False,
            ws_max_size=MAX_MESSAGE_BYTES,
            ws_ping_interval=None,
            lifespan="on",
        )
    )
    task = asyncio.create_task(server.serve())
    while not server.started:
        if task.done():
            task.result()
        await asyncio.sleep(0.01)
    port = server.servers[0].sockets[0].getsockname()[1]
    try:
        yield RunningRelay(app, port)
    finally:
        server.should_exit = True
        await asyncio.wait_for(task, STEP_SECONDS)


@dataclass(slots=True)
class FakeDaemon:
    """A daemon the test drives by hand."""

    socket: ClientConnection
    device_id: str
    opened: dict[int, OpenRequest] = field(default_factory=dict)
    body: dict[int, bytearray] = field(default_factory=dict)
    ended: set[int] = field(default_factory=set)
    resets: dict[int, Reset] = field(default_factory=dict)
    credit: dict[int, int] = field(default_factory=dict)
    _inbox: asyncio.Queue[Frame] = field(default_factory=asyncio.Queue)
    _reader: asyncio.Task[None] | None = None

    @classmethod
    async def connect(cls, relay: RunningRelay, device_id: str | None = None, *, token: str = TOKEN) -> FakeDaemon:
        identity = device_id or new_device_id()
        socket = await connect(
            f"{relay.daemon_url}?device={identity}",
            additional_headers={"Authorization": f"Bearer {token}"},
            subprotocols=[SUBPROTOCOL],  # type: ignore[list-item]
            max_size=MAX_MESSAGE_BYTES,
            ping_interval=None,
        )
        daemon = cls(socket, identity)
        daemon._reader = asyncio.create_task(daemon._read())
        return daemon

    async def _read(self) -> None:
        with contextlib.suppress(Exception):
            async for raw in self.socket:
                assert isinstance(raw, bytes)
                frame = decode(raw)
                if frame.kind is Kind.OPEN:
                    self.opened[frame.stream] = parse_open(frame.payload)
                elif frame.kind is Kind.DATA:
                    self.body.setdefault(frame.stream, bytearray()).extend(frame.payload)
                elif frame.kind is Kind.END:
                    self.ended.add(frame.stream)
                elif frame.kind is Kind.RESET:
                    self.resets[frame.stream] = parse_reset(frame.payload)
                elif frame.kind is Kind.CREDIT:
                    self.credit[frame.stream] = self.credit.get(frame.stream, 0) + parse_credit(frame.payload)
                await self._inbox.put(frame)

    async def next_frame(self) -> Frame:
        return await asyncio.wait_for(self._inbox.get(), STEP_SECONDS)

    async def next_open(self) -> tuple[int, OpenRequest]:
        """The next request the relay opens, skipping body and credit frames of earlier ones."""
        while True:
            frame = await self.next_frame()
            if frame.kind is Kind.OPEN:
                return frame.stream, self.opened[frame.stream]

    async def wait_for(self, predicate: object) -> None:
        """Poll until ``predicate()`` is true (the reader fills the dictionaries in the background)."""
        assert callable(predicate)
        async with asyncio.timeout(STEP_SECONDS):
            while not predicate():
                await asyncio.sleep(0.005)

    async def send(self, kind: Kind, stream: int, payload: bytes = b"") -> None:
        await self.socket.send(encode(Frame(kind, stream, payload)))

    async def head(self, stream: int, status: int = 200, headers: list[tuple[str, str]] | None = None) -> None:
        await self.send(Kind.HEAD, stream, encode_head(ResponseHead(status, headers or [])))

    async def respond(
        self, stream: int, status: int = 200, headers: list[tuple[str, str]] | None = None, body: bytes = b""
    ) -> None:
        await self.head(stream, status, headers)
        if body:
            await self.send(Kind.DATA, stream, body)
        await self.send(Kind.END, stream)

    async def reset(self, stream: int, code: str = "upstream_failed", message: str = "failed") -> None:
        await self.send(Kind.RESET, stream, encode_reset(Reset(code, message)))

    async def grant(self, stream: int, amount: int) -> None:
        await self.send(Kind.CREDIT, stream, encode_credit(amount))

    async def close(self) -> None:
        await self.socket.close()
        if self._reader is not None:
            await self._reader


def routing_cookie(device_id: str) -> dict[str, str]:
    return {"cookie": f"{ROUTING_COOKIE}={device_id}"}


async def start_stream(
    phone: httpx.AsyncClient, daemon: FakeDaemon, path: str, head_headers: list[tuple[str, str]] | None = None
) -> tuple[httpx.Response, int]:
    """Send a GET, play the daemon up to its 200 response head, and return the live response with its stream id.

    A streamed httpx request does not return before the head arrives, so the daemon's part has to run beside it.
    """
    request = asyncio.create_task(
        phone.send(phone.build_request("GET", path, headers=routing_cookie(daemon.device_id)), stream=True)
    )
    stream, _ = await daemon.next_open()
    await daemon.head(stream, 200, head_headers)
    return await request, stream
