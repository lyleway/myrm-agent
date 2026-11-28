"""The latest output of a terminal, bounded in bytes, for a client that attaches later.

[INPUT]
- collections.deque (POS: chunks are dropped from the front whole)

[OUTPUT]
- Scrollback: append output, read back the latest of it

[POS]
What a reloaded page or a second device is shown before the live output continues. The bytes are the terminal's raw
output, escape sequences included, so a terminal emulator replays them into the same picture. A replay that begins in
the middle of something is cut to the next line, or at least to the next whole character, so it never opens with half
an escape sequence or half a character.
"""

from __future__ import annotations

from collections import deque

_UTF8_CONTINUATION = range(0x80, 0xC0)


class Scrollback:
    """The most recent ``limit`` bytes (give or take a chunk) of a terminal's output."""

    def __init__(self, limit: int) -> None:
        self._limit = limit
        self._chunks: deque[bytes] = deque()
        self._size = 0
        self._cut = False

    def append(self, data: bytes) -> None:
        """Keep ``data``; the oldest output is dropped once more than ``limit`` bytes are held."""
        if len(data) >= self._limit:
            self._cut = self._cut or bool(self._size) or len(data) > self._limit
            self._chunks = deque([data[len(data) - self._limit :]])
            self._size = self._limit
            return
        self._chunks.append(data)
        self._size += len(data)
        while self._size > self._limit:
            self._size -= len(self._chunks.popleft())
            self._cut = True

    def snapshot(self) -> bytes:
        """The held output, starting at a line when the oldest of it was dropped."""
        data = b"".join(self._chunks)
        if not self._cut:
            return data
        newline = data.find(b"\n")
        if newline >= 0:
            return data[newline + 1 :]
        start = 0
        while start < len(data) and data[start] in _UTF8_CONTINUATION:
            start += 1
        return data[start:]
