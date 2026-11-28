"""One client watching a terminal: the output it missed, then the output as it arrives.

[INPUT]
- asyncio (POS: wakes the client's sender when output arrives)

[OUTPUT]
- Attachment: an async iterator of output chunks that ends when the terminal ends or the client falls too far behind

[POS]
The seam between a terminal that must never wait for a network client and a client that may be slow. The terminal
``offer``s every chunk without waiting; a client that has not collected the last ``limit`` bytes is dropped rather than
held, so a stalled browser tab cannot make the shell block or the server grow. A dropped client attaches again and is
brought up to date from the scrollback.
"""

from __future__ import annotations

import asyncio
from collections import deque


class Attachment:
    """The output of a terminal as one client sees it.

    Iterate to receive chunks. The iteration ends when the terminal has ended and every chunk was delivered
    (``exit_code`` is then set), when the client was dropped for falling behind (``dropped``) or when ``close`` is called.
    """

    def __init__(self, replay: bytes, *, limit: int) -> None:
        self.replay = replay
        self.exit_code: int | None = None
        self.dropped = False
        self._limit = limit
        self._chunks: deque[bytes] = deque()
        self._pending = 0
        self._ended = False
        self._wake = asyncio.Event()

    def offer(self, chunk: bytes) -> bool:
        """Queue ``chunk`` for the client; ``False`` and the client is dropped when it is ``limit`` bytes behind."""
        if self._ended:
            return False
        if self._pending + len(chunk) > self._limit:
            self.dropped = True
            self._finish()
            return False
        self._chunks.append(chunk)
        self._pending += len(chunk)
        self._wake.set()
        return True

    def end(self, exit_code: int) -> None:
        """The terminal has ended: deliver what is queued, then finish."""
        if not self._ended:
            self.exit_code = exit_code
            self._ended = True
            self._wake.set()

    def close(self) -> None:
        """The client has gone: finish at once and let go of what was queued."""
        self._finish()

    def _finish(self) -> None:
        self._ended = True
        self._chunks.clear()
        self._pending = 0
        self._wake.set()

    def __aiter__(self) -> Attachment:
        return self

    async def __anext__(self) -> bytes:
        while not self._chunks:
            if self._ended:
                raise StopAsyncIteration
            self._wake.clear()
            await self._wake.wait()
        chunk = self._chunks.popleft()
        self._pending -= len(chunk)
        return chunk
