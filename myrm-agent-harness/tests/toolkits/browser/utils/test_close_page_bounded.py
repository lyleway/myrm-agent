"""``close_page_bounded`` returns after its bound whatever the driver does, and never cancels a close it stopped waiting for.

Cancelling a patchright call waits for the driver's answer again, so a close cancelled by ``asyncio.wait_for`` holds its
caller exactly as long as the driver stays silent (a page whose capture registration waits on a stuck frame can keep it
so). The close is left running, and a late answer still ends it.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from unittest.mock import MagicMock

import pytest

from myrm_agent_harness.toolkits.browser.utils import page_health
from myrm_agent_harness.toolkits.browser.utils.page_health import close_page_bounded
from tests.toolkits.browser._silent_call import SilentCall

_BOUND_S = 0.05
_SOON_S = 1.0


@pytest.fixture(autouse=True)
def short_bound(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(page_health, "_CLOSE_TIMEOUT_S", _BOUND_S)
    yield


def _page(close: SilentCall) -> MagicMock:
    page = MagicMock()
    page.close = close.call
    return page


async def test_a_close_nobody_answers_returns_after_its_bound_and_is_left_running_not_cancelled() -> None:
    silent = SilentCall()

    await asyncio.wait_for(close_page_bounded(_page(silent)), timeout=_SOON_S)

    assert not silent.cancelled
    # A late answer still ends the call the caller stopped waiting for.
    silent.answer()
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    assert silent.finished


async def test_a_close_that_answers_has_ended_when_the_call_returns() -> None:
    answered = SilentCall()
    answered.answer()

    await close_page_bounded(_page(answered))

    assert answered.finished


async def test_a_close_that_fails_is_not_raised_to_the_caller() -> None:
    failing = SilentCall()
    failing.answer(failure=RuntimeError("Target page, context or browser has been closed"))

    await close_page_bounded(_page(failing))
