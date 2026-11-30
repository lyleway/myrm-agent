"""One phone request in flight on this daemon: the policy verdict, the local call and the frames either way.

[INPUT]
- app.remote_access.relay.policy (POS: admission and header rules)
- app.remote_access.relay.upstream (POS: the call into the local WebUI)
- app.remote_access.relay.protocol (POS: frames, credit windows)

[OUTPUT]
- Stream: ``start()`` runs the exchange, ``feed(frame)`` delivers what the relay sends for it, ``cancel()`` ends it
- FrameSink: how a stream puts a frame on the shared socket

[POS]
Everything a stream does to the shared socket goes through ``send`` and never raises: a closed socket drops the frame
and the stream ends when the connection cancels it. The request body is pulled by the local call at its own pace and
credit goes back to the relay only after a chunk has been written to the local socket, so a slow WebUI slows the
phone's upload instead of buffering it here. Response bytes leave only as the relay's credit allows, so a slow phone
slows the WebUI's answer the same way.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable, Callable

import httpx

from app.remote_access.relay.policy import Ingress, admit, downstream_headers, upstream_headers
from app.remote_access.relay.protocol import (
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
    encode_credit,
    encode_head,
    encode_reset,
    parse_credit,
    parse_reset,
)
from app.remote_access.relay.upstream import HEAD_TIMEOUT_SECONDS, Upstream

logger = logging.getLogger(__name__)

FrameSink = Callable[[Frame], Awaitable[None]]
_BODYLESS_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


class Stream:
    def __init__(
        self,
        stream_id: int,
        request: OpenRequest,
        *,
        send: FrameSink,
        upstream: Upstream,
        ingress: Ingress,
        finished: Callable[[int], None],
    ) -> None:
        self._id = stream_id
        self._request = request
        self._send = send
        self._upstream = upstream
        self._ingress = ingress
        self._finished = finished
        self._has_body = request.method.upper() not in _BODYLESS_METHODS
        self._request_body: asyncio.Queue[bytes | None] = asyncio.Queue()
        self._queued = 0
        self._response_window = Window()
        self._task: asyncio.Task[None] | None = None

    def start(self) -> None:
        self._task = asyncio.create_task(self._run())

    def cancel(self) -> None:
        self._response_window.close()
        if self._task is not None:
            self._task.cancel()

    async def wait(self) -> None:
        if self._task is not None:
            await asyncio.gather(self._task, return_exceptions=True)

    def feed(self, frame: Frame) -> bool:
        """Deliver a frame the relay sent for this stream; False when the relay broke the protocol."""
        if frame.kind in {Kind.DATA, Kind.END} and not self._has_body:
            return True  # Nothing reads a body for GET, HEAD and OPTIONS, so nothing is kept.
        if frame.kind is Kind.DATA:
            self._queued += len(frame.payload)
            if self._queued > WINDOW + MAX_CHUNK:
                return False
            self._request_body.put_nowait(frame.payload)
        elif frame.kind is Kind.END:
            self._request_body.put_nowait(None)
        elif frame.kind is Kind.CREDIT:
            try:
                self._response_window.give(parse_credit(frame.payload))
            except ProtocolError:
                return False
        elif frame.kind is Kind.RESET:
            try:
                reset = parse_reset(frame.payload)
            except ProtocolError:
                return False
            logger.debug("Relay ended stream %d: %s", self._id, reset.code)
            self.cancel()
        return True

    async def _reset(self, code: ResetCode, message: str) -> None:
        await self._send(Frame(Kind.RESET, self._id, encode_reset(Reset(code, message))))

    async def _run(self) -> None:
        try:
            reason = admit(self._request)
            if reason is not None:
                logger.info("Refused a relayed request: %s", reason)
                await self._reset(ResetCode.FORBIDDEN, reason)
                return
            await self._exchange()
        except StreamClosedError:
            return  # The relay ended the exchange while this side waited for credit.
        except TimeoutError:
            await self._reset(ResetCode.TIMEOUT, "The local WebUI did not answer in time")
        except (httpx.HTTPError, OSError) as exc:
            logger.warning("Local WebUI call for a relayed request failed: %s", exc)
            await self._reset(ResetCode.UPSTREAM, "The local WebUI call failed")
        finally:
            self._response_window.close()
            self._finished(self._id)

    async def _exchange(self) -> None:
        method = self._request.method.upper()
        body = self._body() if self._has_body else None
        headers = upstream_headers(self._request, self._ingress)
        async with asyncio.timeout(HEAD_TIMEOUT_SECONDS):
            response = await self._upstream.open(method, self._request.target, headers, body)
        try:
            # Header bytes pass as latin-1, which round-trips every byte and is what the relay re-encodes.
            raw = [(name.decode("latin-1"), value.decode("latin-1")) for name, value in response.headers.raw]
            head = ResponseHead(response.status_code, downstream_headers(raw))
            await self._send(Frame(Kind.HEAD, self._id, encode_head(head)))
            if method != "HEAD":
                # No chunk size: a sized iterator holds bytes back until it has that many, which would stall a
                # quiet event stream. ``_send_body`` cuts whatever arrives to the frame size.
                async for chunk in response.aiter_raw():
                    await self._send_body(chunk)
            await self._send(Frame(Kind.END, self._id))
        finally:
            await response.aclose()

    async def _body(self) -> AsyncIterator[bytes]:
        while True:
            chunk = await self._request_body.get()
            if chunk is None:
                return
            yield chunk
            # The local call asks for the next chunk only after it wrote this one: now the relay may send more.
            self._queued -= len(chunk)
            await self._send(Frame(Kind.CREDIT, self._id, encode_credit(len(chunk))))

    async def _send_body(self, chunk: bytes) -> None:
        view = memoryview(chunk)
        while view:
            taken = await self._response_window.take(min(len(view), MAX_CHUNK))
            await self._send(Frame(Kind.DATA, self._id, bytes(view[:taken])))
            view = view[taken:]
