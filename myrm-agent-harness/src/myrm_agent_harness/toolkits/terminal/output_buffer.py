"""Flow control between the reader of a pseudo terminal and the consumer of its output.

[INPUT]
- asyncio (POS: wakes the consumer when a chunk arrives)

[OUTPUT]
- OutputBuffer: byte chunks waiting for the consumer, with pause and resume signals for the reader

[POS]
Keeps a process that writes faster than its terminal is read (``yes``, a build log) from filling memory. Past the
high-water mark the reader is paused, so the kernel's buffer of the pseudo terminal fills and the process blocks in
its own write, exactly as it does on a slow terminal; the reader resumes once the consumer has caught up. One consumer
reads at a time. ``feed`` and ``finish`` run on the event loop thread.
"""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import Callable


class OutputBuffer:
    """Chunks the process has written and the consumer has not read yet."""

    def __init__(self, *, high_water: int, pause: Callable[[], None], resume: Callable[[], None]) -> None:
        self._chunks: deque[bytes] = deque()
        self._size = 0
        self._high_water = high_water
        self._pause = pause
        self._resume = resume
        self._paused = False
        self._finished = False
        self._waiter: asyncio.Future[None] | None = None

    @property
    def size(self) -> int:
        """Bytes queued for the consumer."""
        return self._size

    def feed(self, data: bytes) -> None:
        """Queue a chunk; past the high-water mark the reader is told to pause."""
        self._chunks.append(data)
        self._size += len(data)
        self._wake()
        if self._size >= self._high_water and not self._paused:
            self._paused = True
            self._pause()

    def finish(self) -> None:
        """Mark the end of the output: ``read`` returns what is queued, then ``b""``."""
        self._finished = True
        self._wake()

    async def read(self) -> bytes:
        """Return the next chunk, waiting for one; ``b""`` once the output has ended and the queue is empty."""
        while not self._chunks:
            if self._finished:
                return b""
            self._waiter = asyncio.get_running_loop().create_future()
            try:
                await self._waiter
            finally:
                self._waiter = None
        chunk = self._chunks.popleft()
        self._size -= len(chunk)
        # Resuming at half the mark keeps the reader from toggling on every chunk around the threshold.
        if self._paused and self._size < self._high_water // 2:
            self._paused = False
            self._resume()
        return chunk

    def _wake(self) -> None:
        if self._waiter is not None and not self._waiter.done():
            self._waiter.set_result(None)
