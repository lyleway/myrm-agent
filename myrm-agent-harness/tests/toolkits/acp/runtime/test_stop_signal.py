"""``StopSignal``: a wait that a stop cuts short, and what it leaves behind.

The waits themselves are exercised through ``CodexRuntime`` in ``codex/test_codex_runtime_stop.py`` and through
``AcpRuntime`` in ``acp/test_runtime_stop_before_session.py``; here the signal is checked on its own, with the
orderings an agent process cannot be made to produce on demand.
"""

from __future__ import annotations

import asyncio

import pytest

from myrm_agent_harness.toolkits.acp.runtime.stop_signal import StopSignal, WaitStoppedError, stopped_error
from myrm_agent_harness.toolkits.acp.types import AcpErrorCode


async def _stuck(entered: asyncio.Event, log: list[str]) -> None:
    """Work that never finishes by itself and takes a moment to clean up, the way a server process being stopped does."""
    try:
        entered.set()
        await asyncio.Event().wait()
    finally:
        await asyncio.sleep(0.05)
        log.append("cleaned up")


async def test_work_that_finishes_first_returns_its_result() -> None:
    async def work() -> int:
        await asyncio.sleep(0)
        return 7

    assert await StopSignal().guard(work()) == 7


async def test_work_that_fails_without_a_stop_raises_its_own_error() -> None:
    async def work() -> None:
        raise ValueError("refused")

    with pytest.raises(ValueError, match="refused"):
        await StopSignal().guard(work())


async def test_a_stop_asked_before_the_wait_never_starts_the_work() -> None:
    stop = StopSignal()
    stop.request()
    ran: list[str] = []

    async def work() -> None:
        ran.append("started")

    with pytest.raises(WaitStoppedError):
        await stop.guard(work())

    assert ran == []


async def test_a_stop_cancels_the_work_and_is_raised_only_after_the_work_cleaned_up() -> None:
    stop = StopSignal()
    entered = asyncio.Event()
    log: list[str] = []
    guarded = asyncio.create_task(stop.guard(_stuck(entered, log)))
    await entered.wait()

    stop.request()
    with pytest.raises(WaitStoppedError):
        await guarded

    assert log == ["cleaned up"]


async def test_work_that_finished_together_with_the_stop_is_returned_and_the_stop_stays_asked() -> None:
    stop = StopSignal()

    async def work() -> str:
        stop.request()
        return "answer"

    assert await stop.guard(work()) == "answer"
    assert stop.requested


async def test_work_that_failed_together_with_the_stop_is_reported_as_the_stop() -> None:
    stop = StopSignal()

    async def work() -> None:
        stop.request()
        raise RuntimeError("the connection closed")

    with pytest.raises(WaitStoppedError):
        await stop.guard(work())


async def test_a_waiter_that_is_cancelled_takes_the_work_and_the_watch_for_the_stop_with_it() -> None:
    stop = StopSignal()
    entered = asyncio.Event()
    log: list[str] = []
    before = asyncio.all_tasks()
    waiter = asyncio.create_task(stop.guard(_stuck(entered, log)))
    await entered.wait()

    waiter.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiter
    await asyncio.sleep(0)

    assert log == ["cleaned up"]
    assert asyncio.all_tasks() == before


async def test_a_new_turn_starts_without_the_stop_of_the_one_before() -> None:
    stop = StopSignal()
    stop.request()

    stop.reset()

    async def work() -> int:
        return 1

    assert not stop.requested
    assert await stop.guard(work()) == 1


def test_a_stopped_turn_ends_with_a_cancellation_that_is_not_retried() -> None:
    error = stopped_error()

    assert error.code is AcpErrorCode.CANCELLED
    assert not error.retryable
