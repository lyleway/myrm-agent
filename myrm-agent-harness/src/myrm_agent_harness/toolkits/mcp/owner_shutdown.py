"""Stopping a session actor's owner task without interrupting the MCP SDK's stdio transport teardown.

[INPUT]
- mcp.client._transport::TransportStreams (POS: the read/write streams a transport yields; typing only)

[OUTPUT]
- OwnerShutdown: notes when the owner task's transport is being torn down and, for a stdio server, cancels the owner task only outside that

[POS]
Internal support module for ``session_actor.py``.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from mcp.client._transport import TransportStreams


class OwnerShutdown:
    """Cancels an owner task, and with ``guard_teardown`` never while the SDK is tearing its transport down.

    The SDK closes a stdio server inside a shielded scope (close its stdin, wait, terminate, kill) and warns that a
    plain ``Task.cancel`` can still defeat it: an interrupted teardown leaves the server process running and the owner
    task stuck on the process's pipes. Left alone, the teardown is bounded, and the owner then ends by itself because
    its actor is closed.

    A remote server is the opposite case: the SDK ends its session with a request that is not shielded and that waits
    as long as the HTTP read timeout (minutes) when the server never answers. There the cancel is what bounds the
    close, so such a transport is built with ``guard_teardown=False``.
    """

    def __init__(self, *, guard_teardown: bool) -> None:
        self._guard_teardown = guard_teardown
        self._tearing_down = False

    @contextlib.asynccontextmanager
    async def watch(self, transport: AbstractAsyncContextManager[TransportStreams]) -> AsyncIterator[TransportStreams]:
        """Hold *transport* open.

        With ``guard_teardown`` no cancel is sent from the end of the body until the SDK is done with the transport.
        """
        try:
            async with transport as streams:
                try:
                    yield streams
                finally:
                    self._tearing_down = self._guard_teardown
        finally:
            self._tearing_down = False

    def cancel(self, owner: asyncio.Task[None]) -> None:
        if not self._tearing_down:
            owner.cancel()
