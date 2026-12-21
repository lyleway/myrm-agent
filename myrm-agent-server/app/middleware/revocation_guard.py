"""Guard that closes the live connections of a credential class when that class is revoked.

[INPUT]
- app.core.security.auth.connection_registry (POS: live connections per credential class, their generations and the revoke that closes them)
- app.remote_access.mobile_gate::PAIR_TOKEN_AUTH_SOURCE (POS: ``auth_source`` label of a pair token)
- app.remote_access.trust_zone::AdmissionPath (POS: how a request reached the server)

[OUTPUT]
- RevocationGuardMiddleware: pure ASGI middleware that registers authenticated WebSockets and event streams
- credential_class_of: the credential class a request was admitted on, read from the identity the auth middlewares left in ``scope["state"]``

[POS]
Authentication runs once, when a connection opens, so a WebSocket or event stream outlives the credential that admitted
it. This guard sits outside every middleware that reads the identity or writes the response (only the trailing-slash
alias, which rewrites the path and never touches ``send``, is further out), so it sees ``send`` after all of them and
can tell, once the auth middlewares have run, which class of credential admitted the connection, register it under
that class and close it when the class is revoked.
It wraps ``send`` only. A revoked connection is marked closed first, then its real close goes out (WebSocket code 4401,
for an event stream an empty final chunk); from then on the application's ``send`` raises ``OSError``, which is what the
server raises when a peer disconnects, so Starlette turns it into ``WebSocketDisconnect`` or ``ClientDisconnect`` and
even a handler that only sends ends. ``receive`` is left alone (the server wakes a handler blocked in it once the close
is out) and no handler task is cancelled. What a handler of a revoked connection then fails with is its expected end, so
it is swallowed and only its type is logged, at DEBUG. The call of a revoked connection returns only after its close went
out (or its peer is gone): a server closes the transport when the application returns, and a close that a peer that
stopped reading still holds back would then never be written. Anything that is not a registered connection passes
through untouched.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping
from functools import partial

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.security.auth.connection_registry import (
    ConnectionRegistry,
    CredentialClass,
    TrackedConnection,
    connection_registry,
)
from app.remote_access.mobile_gate import PAIR_TOKEN_AUTH_SOURCE
from app.remote_access.trust_zone import AdmissionPath

logger = logging.getLogger(__name__)

REVOKED_CLOSE_CODE = 4401

_SESSION_AUTH_SOURCE = "webui_session"
_OPEN_NETWORK_AUTH_SOURCES = frozenset({"loopback", "tailscale"})
_EVENT_STREAM_MEDIA_TYPE = b"text/event-stream"
_CLOSED_BY_REVOCATION = "The connection was closed because its credential was revoked"


def credential_class_of(state: Mapping[str, object]) -> CredentialClass | None:
    """The class of credential that admitted a request, or None when no revocation reaches it (loopback on this machine, sandbox)."""
    auth_source = state.get("auth_source")
    if auth_source == _SESSION_AUTH_SOURCE:
        return CredentialClass.BROWSER
    if auth_source == PAIR_TOKEN_AUTH_SOURCE:
        return CredentialClass.PAIR
    if auth_source in _OPEN_NETWORK_AUTH_SOURCES and state.get("admission_path") != AdmissionPath.LOOPBACK_DIRECT.value:
        return CredentialClass.OPEN_NETWORK
    return None


def _is_event_stream(response_start: Message) -> bool:
    headers: Iterable[tuple[bytes, bytes]] = response_start.get("headers", ())
    for name, value in headers:
        if name.lower() == b"content-type":
            return value.partition(b";")[0].strip().lower() == _EVENT_STREAM_MEDIA_TYPE
    return False


def _close_message_for(message: Message) -> Message | None:
    """The message that ends the connection ``message`` opens, or None when ``message`` opens no long-lived connection."""
    message_type = message["type"]
    if message_type == "websocket.accept":
        return {"type": "websocket.close", "code": REVOKED_CLOSE_CODE, "reason": "Credential revoked"}
    if message_type == "http.response.start" and _is_event_stream(message):
        return {"type": "http.response.body", "body": b"", "more_body": False}
    return None


class _RequestWatch:
    """The guard's view of one request: decides at its first message whether the response is a live connection, then watches ``send``."""

    __slots__ = ("_connection", "_decided", "_generations", "_registry", "_scope", "_send")

    def __init__(self, registry: ConnectionRegistry, scope: Scope, send: Send) -> None:
        self._registry = registry
        self._scope = scope
        self._send = send
        # Taken before any other middleware ran: a revocation that lands between here and the registration is seen by it.
        self._generations = registry.generations()
        self._decided = False
        self._connection: TrackedConnection | None = None

    @property
    def revoked(self) -> bool:
        return self._connection is not None and self._connection.revoked

    def release(self) -> None:
        if self._connection is not None:
            self._registry.unregister(self._connection)

    async def close_sent(self) -> None:
        """Return once the close of a revoked connection has gone out or its peer is gone; at once for any other connection."""
        if self._connection is not None and self._connection.revoked:
            await self._connection.closed.wait()

    async def send(self, message: Message) -> None:
        connection = self._connection
        if connection is not None:
            if connection.revoked:
                raise OSError(_CLOSED_BY_REVOCATION)
        elif not self._decided:
            self._decided = True
            await self._open(message)
            return
        await self._send(message)

    async def _open(self, message: Message) -> None:
        """Forward the first message; when it opens a WebSocket or event stream of a revocable class, register the connection."""
        close_message = _close_message_for(message)
        credential_class = credential_class_of(self._scope["state"]) if close_message is not None else None
        if close_message is None or credential_class is None:
            await self._send(message)
            return
        connection = TrackedConnection(credential_class, partial(self._send, close_message))
        self._connection = connection
        if message["type"] == "websocket.accept" and self._revoked_since_entry(credential_class):
            # Closing before the accept refuses the handshake, so the client never sees an open connection.
            connection.revoked = True
            await connection.close_quietly()
            raise OSError(_CLOSED_BY_REVOCATION)
        await self._send(message)
        # A revocation may have run while the first message was in flight; there is no await between this check and the registration.
        if self._revoked_since_entry(credential_class):
            connection.revoked = True
            await connection.close_quietly()
        else:
            self._registry.register(connection)

    def _revoked_since_entry(self, credential_class: CredentialClass) -> bool:
        return self._registry.revoked_since(self._generations, credential_class)


class RevocationGuardMiddleware:
    """Register authenticated WebSockets and event streams so that revoking their credential class closes them."""

    def __init__(self, app: ASGIApp, registry: ConnectionRegistry = connection_registry) -> None:
        self.app = app
        self._registry = registry

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        # Created here so that a layer further in that copies the scope still shares the dict the auth middlewares write to.
        scope.setdefault("state", {})
        watch = _RequestWatch(self._registry, scope, send)
        try:
            await self.app(scope, receive, watch.send)
        except Exception as exc:
            # The handler of a revoked connection fails because the connection was closed under it; that is the expected end, not an error.
            if not watch.revoked:
                raise
            logger.debug("Handler of a revoked connection ended with %s", type(exc).__name__)
        finally:
            watch.release()
        # A server closes the transport as soon as the application returns, so a close still held back by a peer that
        # stopped reading would never be written, and the peer would see an abnormal closure instead of the close code.
        await watch.close_sent()
