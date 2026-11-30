"""The response of an E2EE request, sealed on its way out.

[INPUT]
- The ASGI ``send`` of one request that carries an E2EE session, the session, and the request's frame context

[OUTPUT]
- ``SealedResponse``: an ASGI ``send`` that seals a JSON body whole and a ``text/event-stream`` body event by event

[POS]
Response side of ``app/middleware/e2ee.py``. Sealing here, below the routes, means no route has to know about E2EE
and none can forget it: whatever a handler returns to an E2EE request leaves as ciphertext. The status code and the
headers stay readable (an intermediary needs them to move the response); the body, the only place user data is,
does not. A body that is neither JSON nor an event stream cannot be sealed, and an unsealed byte must not leave on
an encrypted session, so it is replaced by a sealed error instead of being passed through.
"""

from __future__ import annotations

import json
import logging
from enum import Enum

from starlette.types import Message, Send

from app.remote_access.e2ee.frames import FrameContext, FrameKind
from app.remote_access.e2ee.session import E2EE_CONTENT_TYPE, E2EESession

logger = logging.getLogger(__name__)

_EVENT_END = b"\n\n"
_UNSEALABLE_STATUS = 500
_UNSEALABLE_DETAIL = "E2EE cannot carry this response type"
# Headers that describe the plaintext body and would lie about the sealed one.
_BODY_HEADERS = frozenset({b"content-length", b"content-type", b"cache-control", b"etag", b"last-modified"})


class _Mode(Enum):
    JSON = "json"
    EVENTS = "events"
    OTHER = "other"


def _mode_of(headers: list[tuple[bytes, bytes]]) -> _Mode:
    content_type = next((value for name, value in headers if name.lower() == b"content-type"), b"").decode("latin-1").lower()
    media_type = content_type.split(";", 1)[0].strip()
    if media_type == "text/event-stream":
        return _Mode.EVENTS
    if media_type == "application/json" or media_type.endswith("+json"):
        return _Mode.JSON
    return _Mode.OTHER


class SealedResponse:
    """An ASGI ``send`` for one E2EE request; the app below it writes plaintext, the server above it sees ciphertext."""

    def __init__(self, send: Send, session: E2EESession, context: FrameContext) -> None:
        self._send = send
        self._session = session
        self._context = context
        self._start: Message | None = None
        self._mode = _Mode.OTHER
        self._body = bytearray()
        self._pending = bytearray()  # event-stream bytes not yet ending an event
        self._finished = False

    async def __call__(self, message: Message) -> None:
        if self._finished:
            return
        if message["type"] == "http.response.start":
            self._start = message
            self._mode = _mode_of(message.get("headers", []))
            if self._mode is _Mode.EVENTS:
                await self._send({**message, "headers": self._sealed_headers(message, content_type=None)})
        elif message["type"] == "http.response.body":
            await self._on_body(message)
        else:
            await self._send(message)

    async def _on_body(self, message: Message) -> None:
        chunk = bytes(message.get("body", b""))
        more = bool(message.get("more_body", False))
        if self._mode is _Mode.EVENTS:
            await self._on_events(chunk, more)
        elif chunk and self._mode is _Mode.OTHER:
            await self._refuse()
        else:
            self._body += chunk
            if not more:
                await self._on_json_end()

    async def _on_events(self, chunk: bytes, more: bool) -> None:
        self._pending += chunk
        while (end := self._pending.find(_EVENT_END)) != -1:
            event = bytes(self._pending[: end + len(_EVENT_END)])
            del self._pending[: end + len(_EVENT_END)]
            await self._send_event(event, more_body=True)
        if not more:
            if self._pending:
                await self._send_event(bytes(self._pending), more_body=True)
                self._pending.clear()
            await self._send({"type": "http.response.body", "body": b"", "more_body": False})
            self._finished = True

    async def _send_event(self, event: bytes, *, more_body: bool) -> None:
        envelope = self._session.seal_envelope(event, self._context, FrameKind.EVENT)
        frame = b"event: e2ee_frame\ndata: " + envelope + _EVENT_END
        await self._send({"type": "http.response.body", "body": frame, "more_body": more_body})

    async def _on_json_end(self) -> None:
        start = self._start
        assert start is not None
        self._finished = True
        if not self._body:
            await self._send(start)
            await self._send({"type": "http.response.body", "body": b"", "more_body": False})
            return
        await self._send_sealed(int(start["status"]), bytes(self._body), start)

    async def _refuse(self) -> None:
        """Replace a response that cannot be sealed by a sealed error, and drop the rest of it."""
        self._finished = True
        logger.warning("E2EE response refused: content type cannot be sealed for %r", self._context.path)
        body = json.dumps({"detail": _UNSEALABLE_DETAIL}, separators=(",", ":")).encode("utf-8")
        await self._send_sealed(_UNSEALABLE_STATUS, body, None)

    async def _send_sealed(self, status: int, body: bytes, start: Message | None) -> None:
        sealed = self._session.seal_envelope(body, self._context, FrameKind.JSON)
        headers = self._sealed_headers(start, content_type=E2EE_CONTENT_TYPE, length=len(sealed))
        await self._send({"type": "http.response.start", "status": status, "headers": headers})
        await self._send({"type": "http.response.body", "body": sealed, "more_body": False})

    @staticmethod
    def _sealed_headers(
        start: Message | None, *, content_type: str | None, length: int | None = None
    ) -> list[tuple[bytes, bytes]]:
        kept = [(name, value) for name, value in (start or {}).get("headers", []) if name.lower() not in _BODY_HEADERS]
        if content_type is None:
            # An event stream keeps its type and its framing; only the events inside it change.
            kept.append((b"content-type", b"text/event-stream; charset=utf-8"))
        else:
            kept.append((b"content-type", content_type.encode("ascii")))
        if length is not None:
            kept.append((b"content-length", str(length).encode("ascii")))
        # A cached copy would be served again with a counter the browser has already seen.
        kept.append((b"cache-control", b"no-store"))
        return kept


__all__ = ["SealedResponse"]
