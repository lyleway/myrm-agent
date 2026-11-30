"""The frames of one live relay socket and the streams running on it.

[INPUT]
- websockets (POS: the connected socket)
- app.remote_access.relay.streams (POS: one phone request in flight)
- app.remote_access.relay.protocol (POS: frames)

[OUTPUT]
- Session: ``serve()`` reads frames until the socket closes, starting a stream per OPEN frame
- MAX_STREAMS: how many requests one socket serves at once

[POS]
The reader loop only decodes and routes frames; each request runs in its own task, so a slow local call never delays
another request or the next frame. A frame the relay should never send closes the socket (protocol violation); a frame
that is wrong for one stream resets only that stream. When the loop ends, for any reason, every stream is cancelled
and awaited, so no local call outlives its socket.
"""

from __future__ import annotations

import asyncio
import contextlib

from websockets.asyncio.client import ClientConnection
from websockets.exceptions import ConnectionClosed

from app.remote_access.relay.policy import Ingress
from app.remote_access.relay.protocol import (
    Frame,
    Kind,
    ProtocolError,
    Reset,
    ResetCode,
    decode,
    encode,
    encode_reset,
    parse_open,
)
from app.remote_access.relay.streams import Stream
from app.remote_access.relay.upstream import Upstream

# Mirrors the relay's per-device limit: a request beyond it is answered busy instead of queued.
MAX_STREAMS = 64
_PROTOCOL_ERROR_CLOSE = 1002
_UNSUPPORTED_DATA_CLOSE = 1003


class Session:
    def __init__(self, socket: ClientConnection, upstream: Upstream, ingress: Ingress) -> None:
        self._socket = socket
        self._upstream = upstream
        self._ingress = ingress
        self._streams: dict[int, Stream] = {}
        self._send_lock = asyncio.Lock()

    async def serve(self) -> None:
        try:
            async for message in self._socket:
                if not await self._dispatch(message):
                    return
        except ConnectionClosed:
            pass
        finally:
            await self._stop_streams()

    async def send(self, frame: Frame) -> None:
        # A socket that closed mid-exchange drops the frame: ``serve`` ends every stream once its loop exits.
        with contextlib.suppress(ConnectionClosed):
            async with self._send_lock:
                await self._socket.send(encode(frame))

    async def _stop_streams(self) -> None:
        streams = list(self._streams.values())
        for stream in streams:
            stream.cancel()
        await asyncio.gather(*(stream.wait() for stream in streams), return_exceptions=True)

    def _finished(self, stream_id: int) -> None:
        self._streams.pop(stream_id, None)

    async def _violation(self, code: int, reason: str) -> bool:
        await self._socket.close(code, reason)
        return False

    async def _dispatch(self, message: str | bytes) -> bool:
        """Route one frame; False once the socket was closed for a protocol violation."""
        if not isinstance(message, bytes):
            return await self._violation(_UNSUPPORTED_DATA_CLOSE, "Binary frames only")
        try:
            frame = decode(message)
        except ProtocolError:
            return await self._violation(_PROTOCOL_ERROR_CLOSE, "Malformed frame")
        if frame.kind is Kind.OPEN:
            return await self._open(frame)
        stream = self._streams.get(frame.stream)
        if stream is not None and not stream.feed(frame):
            stream.cancel()
            await self._reset(frame.stream, ResetCode.PROTOCOL, "Invalid frame for this stream")
        return True

    async def _reset(self, stream_id: int, code: ResetCode, message: str) -> None:
        await self.send(Frame(Kind.RESET, stream_id, encode_reset(Reset(code, message))))

    async def _open(self, frame: Frame) -> bool:
        try:
            request = parse_open(frame.payload)
        except ProtocolError:
            return await self._violation(_PROTOCOL_ERROR_CLOSE, "Malformed request")
        if frame.stream in self._streams:
            return await self._violation(_PROTOCOL_ERROR_CLOSE, "Stream id reused")
        if len(self._streams) >= MAX_STREAMS:
            await self._reset(frame.stream, ResetCode.BUSY, "This desktop is serving too many requests")
            return True
        stream = Stream(
            frame.stream,
            request,
            send=self.send,
            upstream=self._upstream,
            ingress=self._ingress,
            finished=self._finished,
        )
        self._streams[frame.stream] = stream
        stream.start()
        return True
