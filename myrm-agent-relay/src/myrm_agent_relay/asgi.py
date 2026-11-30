"""The relay as an ASGI application: daemon sockets in, phone requests through.

[INPUT]
- myrm_agent_relay.hub (POS: devices and exchanges)
- myrm_agent_relay.proxy (POS: carrying one phone request through a device)
- myrm_agent_relay.edge (POS: scope reads and the relay's own responses)
- myrm_agent_relay.auth (POS: token check, failure limiter, device id pattern)
- myrm_agent_relay.pages (POS: the relay's own responses)
- myrm_agent_relay.protocol (POS: frames)

[OUTPUT]
- RelayApp: ASGI 3 callable handling HTTP, WebSocket and lifespan scopes

[POS]
Routes: ``/healthz`` and ``/robots.txt`` (fixed), ``/v1/daemon`` (WebSocket, bearer token), ``/d/<device>[/path]`` (sets
the routing cookie and redirects, so the page and every call it makes carry no device id in their path, which the
sealed frames are bound to), and everything else is relayed to the device the cookie names. The relay knows no
application paths: what the phone may reach and what must be sealed is decided on the desktop.

It is plain ASGI on purpose: the proxy needs exact control of header lists, disconnect detection and backpressure.
"""

from __future__ import annotations

import contextlib
import logging
import re
from urllib.parse import parse_qs

from myrm_agent_relay.auth import DEVICE_ID_PATTERN, FailureLimiter, TokenCheck
from myrm_agent_relay.config import RelayConfig
from myrm_agent_relay.edge import (
    ROUTING_COOKIE,
    Receive,
    Scope,
    Send,
    first_header,
    reply_factory,
    request_target,
    scope_client,
    scope_headers,
    scope_query,
    scope_text,
    send_reply,
)
from myrm_agent_relay.hub import Device, Hub
from myrm_agent_relay.pages import Failure, Reply, plain_reply
from myrm_agent_relay.protocol import MAX_MESSAGE_BYTES, SUBPROTOCOL, ProtocolError, decode
from myrm_agent_relay.proxy import Proxy

logger = logging.getLogger(__name__)

_COOKIE_MAX_AGE_SECONDS = 30 * 24 * 3600
_DEFAULT_LANDING = "/mobile"
_LANDING = re.compile(r"^/d/([A-Za-z0-9_-]+)(/.*)?$")

# Close codes: policy violation for a bad credential, protocol error for bytes that are not the protocol.
_CLOSE_POLICY = 1008
_CLOSE_PROTOCOL = 1002
_CLOSE_UNSUPPORTED_DATA = 1003


class RelayApp:
    def __init__(self, config: RelayConfig) -> None:
        self.config = config
        self.hub = Hub(config)
        self._proxy = Proxy(config, self.hub)
        self._tokens = TokenCheck(config.tokens)
        self._failures = FailureLimiter()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        kind = scope.get("type")
        if kind == "http":
            await self._http(scope, receive, send)
        elif kind == "websocket":
            await self._websocket(scope, receive, send)
        elif kind == "lifespan":
            await self._lifespan(receive, send)

    async def _lifespan(self, receive: Receive, send: Send) -> None:
        while True:
            message = await receive()
            if message["type"] == "lifespan.startup":
                await send({"type": "lifespan.startup.complete"})
            elif message["type"] == "lifespan.shutdown":
                # uvicorn has already closed the daemon sockets with a restart code; their handlers fail the exchanges.
                await send({"type": "lifespan.shutdown.complete"})
                return

    # --- daemon sockets --------------------------------------------------------------------------------------------

    async def _websocket(self, scope: Scope, receive: Receive, send: Send) -> None:
        await receive()  # websocket.connect
        if scope_text(scope, "path") != "/v1/daemon":
            # Phones never open sockets through the relay: the desktop would have to replay an upgrade it cannot seal.
            await send({"type": "websocket.close", "code": _CLOSE_POLICY})
            return
        peer = scope_client(scope)
        device_id = (parse_qs(scope_query(scope)).get("device") or [""])[0]
        authorization = first_header(scope_headers(scope), "authorization")
        if self._failures.blocked(peer) or not self._tokens.accepts(authorization):
            self._failures.record(peer)
            await send({"type": "websocket.close", "code": _CLOSE_POLICY})
            return
        offered = scope.get("subprotocols")
        if not DEVICE_ID_PATTERN.match(device_id) or not (isinstance(offered, list) and SUBPROTOCOL in offered):
            await send({"type": "websocket.close", "code": _CLOSE_PROTOCOL})
            return
        await send({"type": "websocket.accept", "subprotocol": SUBPROTOCOL})
        await self._serve_device(device_id, receive, send)

    async def _serve_device(self, device_id: str, receive: Receive, send: Send) -> None:
        async def write(data: bytes) -> None:
            await send({"type": "websocket.send", "bytes": data})

        async def close(code: int, reason: str) -> None:
            await send({"type": "websocket.close", "code": code, "reason": reason})

        device = Device(device_id, write, self.hub)
        await self.hub.attach(device, close)
        logger.info("Device connected (%d online)", self.hub.device_count)
        try:
            while True:
                message = await receive()
                if message["type"] == "websocket.disconnect":
                    return
                data = message.get("bytes")
                if not isinstance(data, bytes) or len(data) > MAX_MESSAGE_BYTES:
                    await close(_CLOSE_UNSUPPORTED_DATA, "Binary frames only")
                    return
                await device.handle(decode(data))
        except ProtocolError as exc:
            logger.warning("Closing a device that broke the protocol: %s", exc)
            with contextlib.suppress(ConnectionError, RuntimeError, OSError):
                await close(_CLOSE_PROTOCOL, "Protocol error")
        finally:
            device.shutdown("The desktop disconnected")
            logger.info("Device disconnected (%d online)", self.hub.device_count)

    # --- phone requests --------------------------------------------------------------------------------------------

    async def _http(self, scope: Scope, receive: Receive, send: Send) -> None:
        path = scope_text(scope, "path")
        head_only = scope_text(scope, "method").upper() == "HEAD"
        if path == "/healthz":
            await send_reply(send, plain_reply(200, "ok"), head_only=head_only)
        elif path == "/robots.txt":
            await send_reply(send, plain_reply(200, "User-agent: *\nDisallow: /\n"), head_only=head_only)
        elif path == "/d" or path.startswith("/d/"):
            await self._land(scope, send)
        else:
            await self._proxy.handle(scope, receive, send)

    async def _land(self, scope: Scope, send: Send) -> None:
        """Remember which device this browser talks to, then continue to the page the link names."""
        reply_for = reply_factory(scope_headers(scope))
        raw = request_target(scope)
        match = _LANDING.match(raw.split("?", 1)[0]) if raw else None
        if match is None or not DEVICE_ID_PATTERN.match(match.group(1)):
            await send_reply(send, reply_for(Failure.BAD_REQUEST))
            return
        # One leading slash, and no backslash: ``//host`` or ``/\host`` would turn this redirect into an open one.
        rest = "/" + (match.group(2) or _DEFAULT_LANDING).lstrip("/")
        if "\\" in rest:
            await send_reply(send, reply_for(Failure.BAD_REQUEST))
            return
        query = scope_query(scope)
        location = f"{rest}?{query}" if query else rest
        secure = "; Secure" if scope_text(scope, "scheme") in {"https", "wss"} else ""
        cookie = (
            f"{ROUTING_COOKIE}={match.group(1)}; Path=/; Max-Age={_COOKIE_MAX_AGE_SECONDS}; HttpOnly; SameSite=Lax"
            f"{secure}"
        )
        headers = [
            ("location", location),
            ("set-cookie", cookie),
            ("cache-control", "no-store"),
            ("referrer-policy", "no-referrer"),
        ]
        await send_reply(send, Reply(302, headers, b""))
