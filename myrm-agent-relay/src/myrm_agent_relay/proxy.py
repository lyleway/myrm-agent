"""Relaying one phone request to the device its cookie names, and the answer back.

[INPUT]
- myrm_agent_relay.edge (POS: scope reads, header rules, the relay's own responses)
- myrm_agent_relay.hub (POS: devices and exchanges)
- myrm_agent_relay.config (POS: limits)
- myrm_agent_relay.protocol (POS: open request, reset codes)

[OUTPUT]
- Proxy: ``handle(scope, receive, send)`` carries one HTTP request through a device

[POS]
Two tasks run per request: one pumps the request body to the desktop as credit allows, the other waits for the
response head and pumps the body back as the phone reads it. Either ending the other is how a disconnect, a refusal
or a failed exchange stops the whole request; the exchange is always released and the desktop told if it was cut off.
"""

from __future__ import annotations

import asyncio
import contextlib
from dataclasses import dataclass

from myrm_agent_relay.config import RelayConfig
from myrm_agent_relay.edge import (
    Receive,
    ReplyFor,
    Scope,
    Send,
    first_header,
    forwarded_headers,
    reply_factory,
    request_target,
    response_headers,
    routing_cookie,
    scope_client,
    scope_headers,
    scope_text,
    send_reply,
)
from myrm_agent_relay.hub import DeviceBusyError, DeviceGoneError, Exchange, ExchangeError, Hub
from myrm_agent_relay.pages import Failure
from myrm_agent_relay.protocol import OpenRequest, Reset, ResetCode

_METHODS = frozenset({"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"})
_RESET_FAILURES = {
    ResetCode.TOO_LARGE: Failure.TOO_LARGE,
    ResetCode.TIMEOUT: Failure.TIMEOUT,
    ResetCode.BUSY: Failure.BUSY,
    ResetCode.FORBIDDEN: Failure.FORBIDDEN,
}


def _failure_for(code: str) -> Failure:
    try:
        return _RESET_FAILURES.get(ResetCode(code), Failure.UPSTREAM)
    except ValueError:
        return Failure.UPSTREAM


@dataclass(slots=True)
class _Progress:
    started: bool = False


class Proxy:
    def __init__(self, config: RelayConfig, hub: Hub) -> None:
        self._config = config
        self._hub = hub

    async def handle(self, scope: Scope, receive: Receive, send: Send) -> None:
        headers = scope_headers(scope)
        method = scope_text(scope, "method").upper()
        reply_for = reply_factory(headers)
        head_only = method == "HEAD"
        device_id = routing_cookie(headers)
        if device_id is None:
            await send_reply(send, reply_for(Failure.NO_DEVICE), head_only=head_only)
            return
        device = self._hub.get(device_id)
        if device is None:
            await send_reply(send, reply_for(Failure.OFFLINE, 5), head_only=head_only)
            return
        target = request_target(scope)
        forwarded = forwarded_headers(headers, self._config.max_header_bytes)
        if method not in _METHODS:
            await send_reply(send, reply_for(Failure.METHOD))
            return
        if target is None or forwarded is None:
            await send_reply(send, reply_for(Failure.BAD_REQUEST), head_only=head_only)
            return
        declared = first_header(headers, "content-length")
        if declared.isdigit() and int(declared) > self._config.max_request_bytes:
            await send_reply(send, reply_for(Failure.TOO_LARGE))
            return
        try:
            exchange = await device.open(
                OpenRequest(method=method, target=target, headers=forwarded, peer=scope_client(scope))
            )
        except DeviceBusyError:
            await send_reply(send, reply_for(Failure.BUSY, 2), head_only=head_only)
            return
        except DeviceGoneError:
            await send_reply(send, reply_for(Failure.OFFLINE, 5), head_only=head_only)
            return
        await self._relay(exchange, receive, send, reply_for, head_only=head_only)

    async def _relay(
        self,
        exchange: Exchange,
        receive: Receive,
        send: Send,
        reply_for: ReplyFor,
        *,
        head_only: bool,
    ) -> None:
        progress = _Progress()
        pump = asyncio.create_task(self._pump_request(exchange, receive))
        respond = asyncio.create_task(self._respond(exchange, send, reply_for, progress, head_only=head_only))
        try:
            await asyncio.wait({pump, respond}, return_when=asyncio.FIRST_COMPLETED)
            if not respond.done():
                if pump.done() and pump.result():
                    # The phone went away before the desktop finished: abandon the exchange.
                    respond.cancel()
                else:
                    # The request was refused or the exchange failed; the responder reports it.
                    await asyncio.wait({respond})
        finally:
            for task in (pump, respond):
                task.cancel()
            await asyncio.gather(pump, respond, return_exceptions=True)
            await exchange.cancel(ResetCode.CANCELLED, "The phone disconnected")
            exchange.release()

    async def _pump_request(self, exchange: Exchange, receive: Receive) -> bool:
        """Forward the request body; True once the phone disconnected, False when the exchange cannot go on."""
        total = 0
        ended = False
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return True
            if message["type"] != "http.request":
                continue
            chunk = message.get("body")
            try:
                if isinstance(chunk, bytes) and chunk:
                    total += len(chunk)
                    if total > self._config.max_request_bytes:
                        await exchange.cancel(ResetCode.TOO_LARGE, "Request body is too large")
                        exchange.fail(Reset(ResetCode.TOO_LARGE, "Request body is too large"))
                        return False
                    await exchange.send_body(chunk)
                if not message.get("more_body") and not ended:
                    ended = True
                    await exchange.end_body()
            except (ExchangeError, DeviceGoneError):
                return False

    async def _respond(
        self,
        exchange: Exchange,
        send: Send,
        reply_for: ReplyFor,
        progress: _Progress,
        *,
        head_only: bool,
    ) -> None:
        try:
            head = await exchange.head(self._config.head_timeout_seconds)
            headers = response_headers(head.headers)
            if headers is None or head.status < 200:
                await send_reply(send, reply_for(Failure.UPSTREAM), head_only=head_only)
                await exchange.cancel(ResetCode.PROTOCOL, "Unusable response head")
                return
            await send({"type": "http.response.start", "status": head.status, "headers": headers})
            progress.started = True
            async for chunk in exchange.body(self._config.idle_timeout_seconds):
                await send({"type": "http.response.body", "body": chunk, "more_body": True})
            await send({"type": "http.response.body", "body": b"", "more_body": False})
        except ExchangeError as failed:
            if progress.started:
                # Headers are out, so the status cannot change; ending the body is all that is left to do.
                with contextlib.suppress(ConnectionError, RuntimeError, OSError):
                    await send({"type": "http.response.body", "body": b"", "more_body": False})
                return
            await send_reply(send, reply_for(_failure_for(failed.reset.code)), head_only=head_only)
