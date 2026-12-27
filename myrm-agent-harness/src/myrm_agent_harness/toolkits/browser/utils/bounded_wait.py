"""Waiting for driver calls for a while without ever cancelling them.

[INPUT]
- asyncio (POS: futures and the bounded wait)

[OUTPUT]
- finished_within: whether every call of a group finished within a budget; a call that did not is left running

[POS]
patchright's cancel path waits for the driver's answer again, so ``asyncio.wait_for`` on a call the driver leaves
unanswered (the injection into a page whose main thread is stuck; every call once the client's message loop has ended,
``pool.driver_connection_guard``) holds its caller exactly as long as a call without any timeout. A caller that must not
be held (the close of a browser, the injection of the capture script) waits with this instead and goes on. A call left
running ends with the driver's answer, or with the driver itself, which the pool stops at shutdown. Its outcome is read,
so a failure that arrives after the caller stopped waiting is not reported as never retrieved.
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence


def _read_outcome(call: asyncio.Future[None]) -> None:
    """Read a call's outcome: a failure arriving after the caller stopped waiting is not "never retrieved"."""
    if not call.cancelled():
        call.exception()


async def finished_within(calls: Sequence[asyncio.Future[None]], budget_s: float) -> bool:
    """Whether every call finished within ``budget_s`` seconds; one that did not is left running, never cancelled."""
    for call in calls:
        call.add_done_callback(_read_outcome)
    if not calls:
        return True
    _, unanswered = await asyncio.wait(calls, timeout=budget_s)
    return not unanswered
