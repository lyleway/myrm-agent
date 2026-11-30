"""Connected daemons and the HTTP exchanges they are serving.

[INPUT]
- myrm_agent_relay.protocol (POS: frames, payloads, credit windows)
- myrm_agent_relay.config::RelayConfig (POS: stream and timeout limits)

[OUTPUT]
- Hub: registry of connected devices; a new connection for a device id replaces the old one
- Device: one daemon's socket: opens exchanges, routes the frames it sends back
- Exchange: one phone request in flight: body in, head and body out, credit both ways
- ExchangeError, DeviceBusyError: why an exchange could not complete

[POS]
Transport-free core: it only needs a coroutine that writes one binary message, so the ASGI layer and the tests drive
the same code. Every byte an exchange holds is bounded by credit (WINDOW per direction), so a stalled phone or a stalled
desktop costs the relay one window per exchange and no more.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator, Awaitable, Callable

from myrm_agent_relay.config import RelayConfig
from myrm_agent_relay.protocol import (
    MAX_CHUNK,
    WINDOW,
    Frame,
    Kind,
    OpenRequest,
    ProtocolError,
    Reset,
    ResetCode,
    ResponseHead,
    StreamClosedError,
    Window,
    encode,
    encode_credit,
    encode_open,
    encode_reset,
    parse_credit,
    parse_head,
    parse_reset,
)

logger = logging.getLogger(__name__)

REPLACED_CLOSE_CODE = 4009

Send = Callable[[bytes], Awaitable[None]]


class ExchangeError(Exception):
    """The desktop (or the connection to it) ended the exchange before it completed."""

    def __init__(self, reset: Reset) -> None:
        super().__init__(reset.message)
        self.reset = reset


class DeviceBusyError(Exception):
    """The relay or the device already holds as many exchanges as it allows."""


class DeviceGoneError(Exception):
    """The device disconnected between lookup and use."""


class Exchange:
    def __init__(self, device: Device, stream: int) -> None:
        self._device = device
        self.stream = stream
        self._head: asyncio.Future[ResponseHead] = asyncio.get_running_loop().create_future()
        self._chunks: asyncio.Queue[bytes | Reset | None] = asyncio.Queue()
        self._request_window = Window()
        self._queued = 0
        self._finished = False
        self._released = False

    # --- frames from the desktop ---------------------------------------------------------------------------------

    def on_head(self, head: ResponseHead) -> None:
        if not self._head.done():
            self._head.set_result(head)

    def on_data(self, chunk: bytes) -> bool:
        """Queue response bytes; False when the desktop sent more than the credit it was given."""
        self._queued += len(chunk)
        if self._queued > WINDOW + MAX_CHUNK:
            return False
        self._chunks.put_nowait(chunk)
        return True

    def on_end(self) -> None:
        self._finished = True
        self._chunks.put_nowait(None)

    def on_credit(self, amount: int) -> None:
        self._request_window.give(amount)

    def fail(self, reset: Reset) -> None:
        """End the exchange from the desktop's side or because the connection is gone."""
        self._finished = True
        self._request_window.close()
        if not self._head.done():
            self._head.set_exception(ExchangeError(reset))
            # Nobody may be waiting on the head any more; reading the exception keeps asyncio from logging it.
            self._head.exception()
        self._chunks.put_nowait(reset)

    # --- the phone side ------------------------------------------------------------------------------------------

    async def send_body(self, data: bytes) -> None:
        """Forward request bytes, waiting for the desktop's credit; raises ExchangeError if the exchange ended."""
        view = memoryview(data)
        while view:
            try:
                taken = await self._request_window.take(min(len(view), MAX_CHUNK))
            except StreamClosedError:
                raise ExchangeError(Reset(ResetCode.UPSTREAM, "The desktop ended the request")) from None
            await self._device.send_frame(Frame(Kind.DATA, self.stream, bytes(view[:taken])))
            view = view[taken:]

    async def end_body(self) -> None:
        await self._device.send_frame(Frame(Kind.END, self.stream))

    async def head(self, timeout: float) -> ResponseHead:
        try:
            async with asyncio.timeout(timeout):
                return await asyncio.shield(self._head)
        except TimeoutError:
            await self.cancel(ResetCode.TIMEOUT, "The desktop did not answer in time")
            raise ExchangeError(Reset(ResetCode.TIMEOUT, "The desktop did not answer in time")) from None

    async def body(self, idle_timeout: float) -> AsyncIterator[bytes]:
        while True:
            try:
                item = await asyncio.wait_for(self._chunks.get(), idle_timeout)
            except TimeoutError:
                await self.cancel(ResetCode.TIMEOUT, "The desktop stopped sending")
                raise ExchangeError(Reset(ResetCode.TIMEOUT, "The desktop stopped sending")) from None
            if item is None:
                return
            if isinstance(item, Reset):
                raise ExchangeError(item)
            self._queued -= len(item)
            yield item
            # Credit goes back only once the phone-side write returned, so a slow phone throttles the desktop.
            if not self._finished:
                await self._device.send_frame(Frame(Kind.CREDIT, self.stream, encode_credit(len(item))))

    async def cancel(self, code: ResetCode, message: str) -> None:
        """Tell the desktop to abandon the exchange (a no-op once it has ended)."""
        if not self._finished:
            self._finished = True
            self._request_window.close()
            await self._device.send_frame(
                Frame(Kind.RESET, self.stream, encode_reset(Reset(code, message))), quiet=True
            )

    def release(self) -> None:
        if not self._released:
            self._released = True
            self._request_window.close()
            self._device.forget(self.stream)


class Device:
    def __init__(self, device_id: str, send: Send, hub: Hub) -> None:
        self.id = device_id
        self._send = send
        self._hub = hub
        self._lock = asyncio.Lock()
        self._exchanges: dict[int, Exchange] = {}
        self._next_stream = 1
        self.closed = False

    @property
    def active_exchanges(self) -> int:
        return len(self._exchanges)

    async def open(self, request: OpenRequest) -> Exchange:
        if self.closed:
            raise DeviceGoneError
        config = self._hub.config
        if (
            len(self._exchanges) >= config.max_streams_per_device
            or self._hub.active_exchanges >= config.max_streams_total
        ):
            raise DeviceBusyError
        stream = self._next_stream
        self._next_stream += 1
        exchange = Exchange(self, stream)
        self._exchanges[stream] = exchange
        try:
            await self.send_frame(Frame(Kind.OPEN, stream, encode_open(request)))
        except BaseException:
            exchange.release()
            raise
        return exchange

    async def send_frame(self, frame: Frame, *, quiet: bool = False) -> None:
        """One writer at a time: concurrent exchanges share the socket and each message must go out whole."""
        try:
            async with self._lock:
                await self._send(encode(frame))
        except (ConnectionError, RuntimeError, OSError):
            if not quiet:
                raise DeviceGoneError from None

    def forget(self, stream: int) -> None:
        self._exchanges.pop(stream, None)

    async def handle(self, frame: Frame) -> None:
        """Route one frame from the daemon; raises ProtocolError when the daemon breaks the protocol."""
        exchange = self._exchanges.get(frame.stream)
        if frame.kind is Kind.OPEN:
            raise ProtocolError("A daemon cannot open an exchange")
        if exchange is None:
            # The phone gave up (or the exchange ended) while this frame was in flight.
            return
        if frame.kind is Kind.HEAD:
            exchange.on_head(parse_head(frame.payload))
        elif frame.kind is Kind.DATA:
            if not exchange.on_data(frame.payload):
                await exchange.cancel(ResetCode.PROTOCOL, "More data than credit")
                exchange.fail(Reset(ResetCode.PROTOCOL, "The desktop sent more data than it was allowed"))
        elif frame.kind is Kind.END:
            exchange.on_end()
        elif frame.kind is Kind.RESET:
            exchange.fail(parse_reset(frame.payload))
        elif frame.kind is Kind.CREDIT:
            exchange.on_credit(parse_credit(frame.payload))

    def shutdown(self, reason: str) -> None:
        """The connection is gone: every exchange it served fails at once."""
        self.closed = True
        for exchange in list(self._exchanges.values()):
            exchange.fail(Reset(ResetCode.UPSTREAM, reason))
        self._hub.detach(self)


class Hub:
    def __init__(self, config: RelayConfig) -> None:
        self.config = config
        self._devices: dict[str, Device] = {}
        self._closers: dict[str, Callable[[int, str], Awaitable[None]]] = {}

    @property
    def active_exchanges(self) -> int:
        return sum(device.active_exchanges for device in self._devices.values())

    @property
    def device_count(self) -> int:
        return len(self._devices)

    def get(self, device_id: str) -> Device | None:
        return self._devices.get(device_id)

    async def attach(self, device: Device, close: Callable[[int, str], Awaitable[None]]) -> None:
        """Register a freshly connected device; an earlier connection for the same id is closed, newest wins."""
        previous = self._devices.get(device.id)
        previous_close = self._closers.get(device.id)
        self._devices[device.id] = device
        self._closers[device.id] = close
        if previous is not None:
            previous.shutdown("Replaced by a newer connection")
            if previous_close is not None:
                with contextlib.suppress(ConnectionError, RuntimeError, OSError):
                    await previous_close(REPLACED_CLOSE_CODE, "Replaced by a newer connection")

    def detach(self, device: Device) -> None:
        if self._devices.get(device.id) is device:
            del self._devices[device.id]
            self._closers.pop(device.id, None)
