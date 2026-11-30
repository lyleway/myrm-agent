"""The outbound connection from this machine to the self-hosted relay.

[INPUT]
- websockets (POS: WebSocket client)
- app.remote_access.relay.config (POS: relay address, token, device id)
- app.remote_access.relay.session (POS: the frames of one live socket)

[OUTPUT]
- Connector: ``run()`` keeps one connection to the relay alive until cancelled or until the relay refuses this desktop
- LinkState: off / connecting / connected / failed; the connector reports the last three through a callback
- Backoff: reconnect delay policy

[POS]
This desktop dials out and never listens, so nothing here depends on an open inbound port. The connection runs one
reader loop that only decodes frames and hands them to per-request streams, so a slow request never delays another.
Failures that retrying cannot fix end the loop and are reported as ``failed``: a token the relay refused, and a second
desktop that took this device id. Everything else (network, relay restart, a closed socket) retries with exponential
backoff and jitter, and a connection that stayed up long enough starts the delay over.
"""

from __future__ import annotations

import asyncio
import logging
import random
import time
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum

from websockets.asyncio.client import connect
from websockets.datastructures import Headers as WebSocketHeaders
from websockets.exceptions import InvalidHandshake, InvalidStatus, InvalidURI
from websockets.frames import CloseCode
from websockets.typing import Subprotocol

from app.remote_access.relay.config import RelaySettings
from app.remote_access.relay.policy import Ingress
from app.remote_access.relay.protocol import MAX_MESSAGE_BYTES, SUBPROTOCOL
from app.remote_access.relay.session import Session
from app.remote_access.relay.upstream import Upstream

logger = logging.getLogger(__name__)

# What the relay sends when a newer desktop takes this device id.
REPLACED_CLOSE_CODE = 4009
_HANDSHAKE_REJECTED = 403
_PING_SECONDS = 20.0
_OPEN_TIMEOUT_SECONDS = 15.0
_CLOSE_TIMEOUT_SECONDS = 5.0


class LinkState(StrEnum):
    # No connector is running; the connector itself never reports it.
    OFF = "off"
    CONNECTING = "connecting"
    CONNECTED = "connected"
    FAILED = "failed"


LinkReport = Callable[[LinkState, str], None]


@dataclass(frozen=True, slots=True)
class Backoff:
    initial: float = 1.0
    maximum: float = 60.0
    # A connection that lasted this long was healthy, so the next failure starts over from ``initial``.
    stable_after: float = 30.0
    jitter: float = 0.2

    def after(self, delay: float, lived: float) -> float:
        """The delay to wait after a connection that lived ``lived`` seconds when the last delay was ``delay``."""
        if lived >= self.stable_after:
            return self.initial
        return min(delay * 2, self.maximum)

    def spread(self, delay: float) -> float:
        return delay * random.uniform(1 - self.jitter, 1 + self.jitter)  # noqa: S311 - jitter, not security


@dataclass(frozen=True, slots=True)
class _Outcome:
    reason: str
    terminal: bool = False


class Connector:
    def __init__(
        self,
        settings: RelaySettings,
        upstream: Upstream,
        report: LinkReport,
        *,
        backoff: Backoff = Backoff(),  # noqa: B008 - immutable
    ) -> None:
        self._settings = settings
        self._upstream = upstream
        self._report = report
        self._backoff = backoff
        self._ingress = Ingress(host=settings.host, scheme=settings.scheme)

    async def run(self) -> None:
        delay = self._backoff.initial
        reason = ""
        while True:
            started = time.monotonic()
            # The last failure stays visible while the next attempt is under way.
            self._report(LinkState.CONNECTING, reason)
            outcome = await self._attempt()
            if outcome.terminal:
                self._report(LinkState.FAILED, outcome.reason)
                return
            reason = outcome.reason
            self._report(LinkState.CONNECTING, reason)
            delay = self._backoff.after(delay, time.monotonic() - started)
            await asyncio.sleep(self._backoff.spread(delay))

    async def _attempt(self) -> _Outcome:
        try:
            async with connect(
                self._settings.socket_url,
                subprotocols=[Subprotocol(SUBPROTOCOL)],
                additional_headers=WebSocketHeaders({"Authorization": f"Bearer {self._settings.token}"}),
                max_size=MAX_MESSAGE_BYTES,
                ping_interval=_PING_SECONDS,
                ping_timeout=_PING_SECONDS,
                open_timeout=_OPEN_TIMEOUT_SECONDS,
                close_timeout=_CLOSE_TIMEOUT_SECONDS,
                # Frames are already end-to-end encrypted or small control JSON; compressing them only costs CPU.
                compression=None,
            ) as socket:
                self._report(LinkState.CONNECTED, "")
                logger.info("Connected to the relay at %s", self._settings.base_url)
                try:
                    await Session(socket, self._upstream, self._ingress).serve()
                finally:
                    # A stop (settings change, shutdown) is "going away" to the relay, not an internal error.
                    await socket.close(CloseCode.GOING_AWAY)
                code = socket.close_code
        except InvalidStatus as exc:
            status = exc.response.status_code
            if status == _HANDSHAKE_REJECTED:
                return _Outcome("The relay rejected this desktop's token or device id", terminal=True)
            return _Outcome(f"The relay answered HTTP {status}")
        except InvalidURI:
            return _Outcome("The relay address is not a valid WebSocket address", terminal=True)
        except (OSError, TimeoutError, InvalidHandshake) as exc:
            return _Outcome(f"Cannot reach the relay: {exc}")
        if code == REPLACED_CLOSE_CODE:
            return _Outcome("Another desktop connected to the relay with this device id", terminal=True)
        return _Outcome("The relay closed the connection")
