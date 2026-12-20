"""``finished_within`` waits for driver calls for a budget and never cancels the ones that outlast it.

Cancelling a patchright call waits for the driver's answer again, so a call cancelled by ``asyncio.wait_for`` holds its
caller exactly as long as the driver stays silent. The helper lets the caller go on while the call runs.
"""

from __future__ import annotations

import asyncio
import gc

from myrm_agent_harness.toolkits.browser.utils.bounded_wait import finished_within
from tests.toolkits.browser._silent_call import SilentCall

_BUDGET_S = 0.05
_SOON_S = 1.0


async def test_no_calls_have_all_finished() -> None:
    assert await finished_within([], _BUDGET_S) is True


async def test_calls_answered_within_the_budget_have_finished() -> None:
    first, second = SilentCall(), SilentCall()
    first.answer()
    second.answer()

    assert await finished_within([asyncio.ensure_future(first.call()), asyncio.ensure_future(second.call())], _SOON_S)
    assert first.finished and second.finished


async def test_one_call_that_outlasts_the_budget_is_left_running_not_cancelled() -> None:
    answered, silent = SilentCall(), SilentCall()
    answered.answer()

    assert not await finished_within(
        [asyncio.ensure_future(answered.call()), asyncio.ensure_future(silent.call())], _BUDGET_S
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
        silent = SilentCall()
        assert not await finished_within([asyncio.ensure_future(silent.call())], _BUDGET_S)

        silent.answer(failure=RuntimeError("closed too late"))
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        gc.collect()
    finally:
        loop.set_exception_handler(None)

    assert reported == []
