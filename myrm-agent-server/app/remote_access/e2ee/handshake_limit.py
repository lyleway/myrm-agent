"""Per-source limit on E2EE handshakes.

[INPUT]
- app.core.security.auth.failed_attempt_guard::FailedAttemptGuard (POS: per-key counter over a sliding window)

[OUTPUT]
- HANDSHAKES_PER_MINUTE: how many handshakes one source may start per minute
- admit_handshake: counts a handshake from a source and reports how long it must wait when it is over the limit

[POS]
A handshake needs no identity, and every one that succeeds takes a slot in the session store, which evicts the
session that expires first once it is full. Without a limit a single source could flood handshakes and push other
devices' live sessions out, and each of them would have to handshake again.

The source is the address ``app.core.security.client_address.client_ip`` reports, so a header the visitor writes
cannot dodge the limit. Behind a proxy that uvicorn is not told about, every visitor shares the proxy's address:
the limit stays strict, and 30 a minute is far above what a person's devices need. State is in-process and bounded
(a multi-process server counts per process).
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Final

from app.core.security.auth.failed_attempt_guard import FailedAttemptGuard

HANDSHAKES_PER_MINUTE: Final = 30
_WINDOW_SECONDS: Final = 60.0


def _new_guard(clock: Callable[[], float] = time.monotonic) -> FailedAttemptGuard:
    return FailedAttemptGuard(max_failures=HANDSHAKES_PER_MINUTE, window_seconds=_WINDOW_SECONDS, clock=clock)


_guard = _new_guard()


def admit_handshake(source: str) -> int | None:
    """Count a handshake from *source*; ``None`` when it may go ahead, else the seconds it must wait.

    A refused handshake is not counted, so a source that backs off is let in again once its oldest handshake leaves
    the window instead of being held out for as long as it keeps knocking.
    """
    retry_after = _guard.retry_after(source)
    if retry_after is not None:
        return retry_after
    _guard.record_failure(source)
    return None
