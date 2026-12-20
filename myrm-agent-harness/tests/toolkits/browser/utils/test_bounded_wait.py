"""``finished_within`` waits for driver calls for a budget and never cancels the ones that outlast it.

Cancelling a patchright call waits for the driver's answer again, so a call cancelled by ``asyncio.wait_for`` holds its
caller exactly as long as the driver stays silent. The helper lets the caller go on while the call runs.
"""

from __future__ import annotations

import asyncio
import gc

from myrm_agent_harness.toolkits.browser.utils.bounded_wait import finished_within

_BUDGET_S = 0.05
_SOON_S = 1.0


class _Call:
    """A driver call nobody answers until ``answer`` is called; records whether it was cancelled."""

    def __init__(self) -> None:
        self._answered = asyncio.Event()
        self.cancelled = False
        self.finished = False
        self.failure: Exception | None = None

    async def run(self) -> None:
        try:
            await self._answered.wait()
        except asyncio.CancelledError:
            self.cancelled = True
            raise
        if self.failure is not None:
            raise self.failure
        self.finished = True

    def answer(self, *, failure: Exception | None = None) -> None:
        self.failure = failure
        self._answered.set()


async def test_no_calls_have_all_finished() -> None:
    assert await finished_within([], _BUDGET_S) is True


async def test_calls_answered_within_the_budget_have_finished() -> None:
    first, second = _Call(), _Call()
    first.answer()
    second.answer()

    assert await finished_within([asyncio.ensure_future(first.run()), asyncio.ensure_future(second.run())], _SOON_S)
    assert first.finished and second.finished


async def test_one_call_that_outlasts_the_budget_is_left_running_not_cancelled() -> None:
    answered, silent = _Call(), _Call()
    answered.answer()

    assert not await finished_within(
        [asyncio.ensure_future(answered.run()), asyncio.ensure_future(silent.run())], _BUDGET_S
    )

    assert not silent.cancelled
    # A late answer still ends the call the caller stopped waiting for.
    silent.answer()
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    assert silent.finished


async def test_a_failure_that_arrives_after_the_wait_ended_is_not_reported_as_never_retrieved() -> None:
    loop = asyncio.get_running_loop()
    reported: list[dict[str, object]] = []
    loop.set_exception_handler(lambda _loop, context: reported.append(context))
    try:
        silent = _Call()
        assert not await finished_within([asyncio.ensure_future(silent.run())], _BUDGET_S)

        silent.answer(failure=RuntimeError("closed too late"))
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        gc.collect()
    finally:
        loop.set_exception_handler(None)

    assert reported == []
