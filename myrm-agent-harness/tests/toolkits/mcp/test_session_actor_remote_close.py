"""Closing a connected remote session must not wait for a server that never answers the session-ending request.

A streamable-HTTP transport sends a ``DELETE`` as it closes, and the HTTP client waits up to 300 s for the answer.
``MCPSessionActor.close`` ends that wait by cancelling the owner task once the drain grace is over. The cancel that is
withheld while the SDK stops a stdio server (its teardown is shielded and a cancel there leaves the process running)
has no business here: a remote teardown is network I/O, and holding the cancel back would hold ``close`` for the whole
read timeout, with the caller of ``get_connection`` waiting behind it.
"""

from __future__ import annotations

import asyncio
import contextlib
import time

import pytest
from starlette.types import ASGIApp, Receive, Scope, Send

from myrm_agent_harness.toolkits.mcp import session_actor as session_actor_module
from tests.support.mcp_testkit.gated_pool import serve_behind
from tests.support.mcp_testkit.live_server import build_probe_mcp_server

_DRAIN_GRACE_S = 1.0
# The HTTP client's read timeout is 300 s; anything near it means close waited for the unanswered request.
_PATIENCE_S = 10.0


class _StallSessionEnd:
    """Serves a real server, except that its ``DELETE`` (the session-ending request) is left unanswered until released."""

    def __init__(self, app: ASGIApp) -> None:
        self._app = app
        self.stalled = 0
        self.release = asyncio.Event()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] != "DELETE":
            await self._app(scope, receive, send)
            return
        self.stalled += 1
        await self.release.wait()
        with contextlib.suppress(Exception):
            await send({"type": "http.response.start", "status": 204, "headers": []})
            await send({"type": "http.response.body", "body": b""})


async def test_closing_a_connected_session_does_not_wait_for_an_unanswered_session_end(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(session_actor_module, "_CLOSE_TIMEOUT", _DRAIN_GRACE_S)
    gate = _StallSessionEnd(build_probe_mcp_server().streamable_http_app())
    async with serve_behind(gate, "streamable_http") as served:
        connection, _ = await served.echo()

        began = time.monotonic()
        try:
            await asyncio.wait_for(connection.close(), timeout=_PATIENCE_S)
            closed_after = time.monotonic() - began
        finally:
            gate.release.set()

    assert gate.stalled == 1, "the transport sent no session-ending request, so nothing was waited for"
    assert closed_after < _PATIENCE_S / 2
