"""Daemon authentication: bearer tokens and a limit on failed attempts.

[INPUT]
- (stdlib only)

[OUTPUT]
- TokenCheck: constant-time comparison of a presented token against the configured ones
- FailureLimiter: refuses a client address after too many failed attempts in a window
- DEVICE_ID_PATTERN: what a device id may look like

[POS]
Only daemons authenticate to the relay. A phone holds no relay credential: what it may do is decided by the desktop
(pair token inside the E2EE session), and the relay can neither read nor mint that.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import time
from collections import OrderedDict, deque

# 16 random bytes in unpadded base64url is 22 characters; longer ids are allowed, shorter ones are guessable.
DEVICE_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{22,64}$")

_BEARER_PREFIX = "bearer "


class TokenCheck:
    def __init__(self, tokens: tuple[str, ...]) -> None:
        # Digests make every comparison the same length, so neither the token length nor its prefix leaks through timing.
        self._digests = tuple(hashlib.sha256(token.encode("utf-8")).digest() for token in tokens)

    def accepts(self, authorization: str) -> bool:
        if not authorization.lower().startswith(_BEARER_PREFIX):
            return False
        presented = hashlib.sha256(authorization[len(_BEARER_PREFIX) :].strip().encode("utf-8")).digest()
        # Every configured token is compared even after a match, so the position of the match does not leak either.
        matches = [hmac.compare_digest(presented, digest) for digest in self._digests]
        return any(matches)


class FailureLimiter:
    """Sliding window of failed attempts per client address, bounded in memory."""

    def __init__(self, *, max_failures: int = 10, window_seconds: float = 60.0, max_clients: int = 4096) -> None:
        self._max_failures = max_failures
        self._window = window_seconds
        self._max_clients = max_clients
        self._failures: OrderedDict[str, deque[float]] = OrderedDict()

    def blocked(self, client: str, now: float | None = None) -> bool:
        attempts = self._failures.get(client)
        if attempts is None:
            return False
        self._expire(attempts, time.monotonic() if now is None else now)
        return len(attempts) >= self._max_failures

    def record(self, client: str, now: float | None = None) -> None:
        moment = time.monotonic() if now is None else now
        attempts = self._failures.setdefault(client, deque())
        self._failures.move_to_end(client)
        self._expire(attempts, moment)
        attempts.append(moment)
        while len(self._failures) > self._max_clients:
            self._failures.popitem(last=False)

    def _expire(self, attempts: deque[float], now: float) -> None:
        while attempts and now - attempts[0] > self._window:
            attempts.popleft()
