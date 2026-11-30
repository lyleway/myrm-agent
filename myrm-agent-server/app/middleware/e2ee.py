"""ASGI middleware: open the E2EE request, seal its response.

[INPUT]
- ASGI http scope with an optional X-E2EE-Session header
- app.middleware.asgi_body (POS: read and replay a request body on the receive channel)

[OUTPUT]
- The pair token and the body of the request in plaintext, for every layer below
- The response of the request sealed on its way out (JSON whole, event streams per event)
- scope state ``e2ee_session_id`` / ``e2ee_session`` / ``e2ee_pair_token`` (read as ``request.state``)

[POS]
Middleware layer. Sits before auth handlers in the ASGI pipeline. It is pure ASGI on purpose: the decrypted body
is served on ``receive``, so the layers below (BaseHTTPMiddleware ones included) and the route read plaintext, and
the response is sealed on ``send``, so no route has to know about E2EE.
A request that names a session the daemon does not hold (expired, evicted, daemon restarted) is answered 409 before
it reaches any handler: nothing ran, so the browser can handshake again and send the same request.
"""

from __future__ import annotations

import logging

from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from app.middleware.asgi_body import METHODS_WITH_BODY, describe_replaced_body, read_request_body, replay_request_body
from app.remote_access.e2ee import (
    E2EE_PAIR_CIPHERTEXT_HEADER,
    E2EE_SESSION_HEADER,
    E2EECryptoError,
    E2EESession,
    FrameContext,
    FrameKind,
    SealedResponse,
    get_e2ee_session_store,
    parse_envelope,
)

logger = logging.getLogger(__name__)

_PLAINTEXT_CONTENT_TYPE = "application/json"
SESSION_UNKNOWN_CODE = "e2ee_session_unknown"


def _stripped(value: str | None) -> str | None:
    if value is None:
        return None
    return value.strip() or None


def frame_context_of(scope: Scope) -> FrameContext:
    """The method and the path the browser sealed its frames for."""
    return FrameContext(method=scope["method"], path=scope["path"])


class E2EEMiddleware:
    """Open the pair token and the JSON body of an E2EE request, and seal what answers it."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = Headers(scope=scope)
        session_id = _stripped(headers.get(E2EE_SESSION_HEADER))
        if session_id is None:
            await self.app(scope, receive, send)
            return

        store = get_e2ee_session_store()
        session = await store.get(session_id)
        if session is None:
            await JSONResponse(
                status_code=409,
                content={"detail": "E2EE session expired", "code": SESSION_UNKNOWN_CODE},
                headers={"Cache-Control": "no-store"},
            )(scope, receive, send)
            return

        context = frame_context_of(scope)
        state = scope.setdefault("state", {})
        state["e2ee_session_id"] = session.session_id
        state["e2ee_session"] = session

        try:
            self._open_pair_token(scope, headers, session, context)
            scope, receive = await self._open_body(scope, receive, session, context)
        except E2EECryptoError as exc:
            logger.warning("E2EE open failed for %s %r: %s", context.method, context.path, exc)
            await JSONResponse(status_code=400, content={"detail": "E2EE decrypt failed"}, headers={"Cache-Control": "no-store"})(
                scope, receive, send
            )
            return

        await store.refresh(session.session_id)
        await self.app(scope, receive, SealedResponse(send, session, context))

    @staticmethod
    def _open_pair_token(scope: Scope, headers: Headers, session: E2EESession, context: FrameContext) -> None:
        frame = _stripped(headers.get(E2EE_PAIR_CIPHERTEXT_HEADER))
        if frame:
            scope["state"]["e2ee_pair_token"] = session.open(frame, context, FrameKind.PAIR).decode("utf-8")

    @staticmethod
    async def _open_body(scope: Scope, receive: Receive, session: E2EESession, context: FrameContext) -> tuple[Scope, Receive]:
        if scope["method"] not in METHODS_WITH_BODY:
            return scope, receive
        raw = await read_request_body(receive)
        if not raw:
            return scope, replay_request_body(raw, receive)
        # An E2EE session carries nothing in the clear: a body that is not a sealed envelope is refused, not passed on.
        plain = session.open(parse_envelope(raw), context, FrameKind.BODY)
        return describe_replaced_body(scope, plain, content_type=_PLAINTEXT_CONTENT_TYPE), replay_request_body(plain, receive)


__all__ = ["E2EEMiddleware", "SESSION_UNKNOWN_CODE", "frame_context_of"]
