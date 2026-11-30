"""Transport frames of an E2EE session: one counter-numbered, context-bound AEAD message each.

[INPUT]
- A direction key of the finished Noise handshake and the frame's associated data

[OUTPUT]
- ``FrameSender`` / ``FrameReceiver``: seal and open frames of one direction
- ``ReplayWindow``: the sliding window that refuses a counter it has seen
- ``FrameContext`` / ``FrameKind``: what a frame is for, bound into its associated data

[POS]
Pure transport state, no I/O. A frame is ``LE64(counter) || ChaCha20-Poly1305(counter, ad, plaintext)``.
HTTP requests overlap and may arrive in any order, so the counter travels with the frame instead of being counted
by the receiver, and the receiver keeps a window instead of a position. The associated data names the frame's
kind, the request method and the request path: an intermediary that holds a frame can neither replay it (counter)
nor aim it at another endpoint or use it as another kind of message (context).
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from enum import Enum

from app.remote_access.e2ee.crypto import E2EECryptoError
from app.remote_access.e2ee.noise import COUNTER_LIMIT, TAG_BYTES, aead_open, aead_seal

FRAME_VERSION = 2
# Wider than WireGuard's 8192: a slow response must not fall behind the counters a chatty event stream keeps moving.
REPLAY_WINDOW_SIZE = 65536
_COUNTER_BYTES = 8
_CONTEXT_TAG = b"myrm-e2ee/%d" % FRAME_VERSION


class FrameKind(str, Enum):
    """What a frame carries; a frame opens only as the kind it was sealed as."""

    BODY = "body"
    PAIR = "pair"
    JSON = "json"
    EVENT = "event"


@dataclass(frozen=True, slots=True)
class FrameContext:
    """The request a frame belongs to: its method and its path as the router sees it (percent-decoded, no query string).

    The decoded path is the one an intermediary cannot change without changing the route: a proxy that re-encodes
    ``%7e`` as ``~`` leaves it intact, while ``/a%2Fb`` and ``/a/b`` reach the same handler anyway.
    """

    method: str
    path: str

    def associated_data(self, kind: FrameKind) -> bytes:
        return b"\x00".join(
            (_CONTEXT_TAG, kind.value.encode("ascii"), self.method.upper().encode("ascii"), self.path.encode("utf-8"))
        )


class ReplayWindow:
    """Remembers which of the last ``size`` counters were seen. Ask first (``accepts``), commit only after the frame
    authenticated (``commit``): a forged frame must never move the window."""

    __slots__ = ("_mask", "_seen", "_size", "_top")

    def __init__(self, size: int = REPLAY_WINDOW_SIZE) -> None:
        self._size = size
        self._mask = (1 << size) - 1
        self._top = -1
        self._seen = 0  # bit i set: counter ``top - i`` was seen

    def accepts(self, counter: int) -> bool:
        if not 0 <= counter < COUNTER_LIMIT:
            return False
        if counter > self._top:
            return True
        offset = self._top - counter
        return offset < self._size and not (self._seen >> offset) & 1

    def commit(self, counter: int) -> None:
        if counter > self._top:
            shift = counter - self._top
            self._seen = 1 if shift >= self._size else ((self._seen << shift) | 1) & self._mask
            self._top = counter
        else:
            self._seen |= 1 << (self._top - counter)


class FrameSender:
    """Seals the frames of one direction, each under the next counter."""

    def __init__(self, key: bytes) -> None:
        self._key = key
        self._next = 0
        self._lock = threading.Lock()

    def seal(self, plaintext: bytes, ad: bytes) -> bytes:
        with self._lock:
            counter = self._next
            if counter >= COUNTER_LIMIT:
                raise E2EECryptoError("Session exhausted its counters")
            self._next += 1
        return counter.to_bytes(_COUNTER_BYTES, "little") + aead_seal(self._key, counter, ad, plaintext)


class FrameReceiver:
    """Opens the frames of one direction, once each."""

    def __init__(self, key: bytes, window_size: int = REPLAY_WINDOW_SIZE) -> None:
        self._key = key
        self._window = ReplayWindow(window_size)

    def open(self, frame: bytes, ad: bytes) -> bytes:
        if len(frame) < _COUNTER_BYTES + TAG_BYTES:
            raise E2EECryptoError("Frame too short")
        counter = int.from_bytes(frame[:_COUNTER_BYTES], "little")
        if not self._window.accepts(counter):
            raise E2EECryptoError("Frame counter rejected")
        plaintext = aead_open(self._key, counter, ad, frame[_COUNTER_BYTES:])
        # Nothing awaits between the check above and this commit, so two requests cannot both pass with one counter.
        self._window.commit(counter)
        return plaintext


__all__ = [
    "FRAME_VERSION",
    "REPLAY_WINDOW_SIZE",
    "FrameContext",
    "FrameKind",
    "FrameReceiver",
    "FrameSender",
    "ReplayWindow",
]
