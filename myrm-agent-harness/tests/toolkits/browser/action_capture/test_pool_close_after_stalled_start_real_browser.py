"""Real-Chromium behaviour of closing a page, and the pool that holds it, after a recording gave up starting on it.

A cross-site iframe that never answers leaves the registration of the capture binding (``expose_function``)
unanswered, and ``start`` gives up and leaves that call running. When the page closes the driver answers the call, and
the object that answer carries is created under the page the client has already disposed. Without
``driver_connection_guard`` patchright's client ends its whole message loop for that creation: no call on any page the
driver serves is answered afterwards, and the close of the pool runs into its bounds (the pages' 2 s, then 5 s for the
contexts and 5 s for the browser). A pool closes its browsers together, so one browser's bound is the bound of the pool
however many browsers hold such a page. The pages are those of ``_cross_site_iframes``. Run with:
`pytest -m integration tests/toolkits/browser/action_capture/test_pool_close_after_stalled_start_real_browser.py`.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Iterator

import pytest
from patchright.async_api import Page

from myrm_agent_harness.toolkits.browser.action_capture import (
    ActionCaptureEngine,
    CaptureAttachTimeoutError,
    capture_engine,
)
from myrm_agent_harness.toolkits.browser.pool import ContextType
from myrm_agent_harness.toolkits.browser.utils import page_health
from myrm_agent_harness.toolkits.browser.utils.page_health import close_page_bounded
from tests.toolkits.browser._browser_available import chromium_available
from tests.toolkits.browser._cross_site_iframes import iframe_pool_page, iframe_pool_pages, load_iframe

pytestmark = [
    pytest.mark.integration,
    pytest.mark.asyncio,
    pytest.mark.skipif(not chromium_available(), reason="Chromium not available"),
]

_BUDGET_S = 2.0
# What a call may spend on a machine that is not idle: below the 12 s that the close of the pool takes without the guard.
_WORK_S = 8.0
# The driver answers the registration within milliseconds of the close; this is the margin to be sure it has.
_LATE_ANSWER_S = 1.0


@pytest.fixture(autouse=True)
def short_budget(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(capture_engine, "ATTACH_BUDGET_S", _BUDGET_S)
    yield


async def _stall_the_registration(page: Page) -> None:
    await load_iframe(page, "stuck", "http://first.example/stuck")
    with pytest.raises(CaptureAttachTimeoutError):
        await ActionCaptureEngine(page).start()


async def _returns_within(call: Awaitable[object], seconds: float) -> bool:
    """Waits without cancelling: a cancelled call that is not answered would hold this test."""
    done, _ = await asyncio.wait({asyncio.ensure_future(call)}, timeout=seconds)
    return bool(done)


async def test_closing_a_page_whose_registration_is_unanswered_returns_within_its_bound() -> None:
    async with iframe_pool_page() as (_, page):
        await _stall_the_registration(page)
        started = time.monotonic()

        assert await _returns_within(close_page_bounded(page), page_health._CLOSE_TIMEOUT_S + _WORK_S)

        assert time.monotonic() - started < page_health._CLOSE_TIMEOUT_S + _WORK_S


async def test_a_page_closed_with_an_unanswered_registration_leaves_the_other_pages_of_the_pool_answering() -> None:
    async with iframe_pool_page() as (pool, page):
        other, _ = await pool.acquire_page(ContextType.AGENT)
        await _stall_the_registration(page)

        await close_page_bounded(page)
        await asyncio.sleep(_LATE_ANSWER_S)

        assert await _returns_within(other.evaluate("1 + 1"), _WORK_S)


async def test_closing_the_pool_that_holds_such_a_page_is_not_held_up() -> None:
    async with iframe_pool_page() as (pool, page):
        await _stall_the_registration(page)

        assert await _returns_within(pool.shutdown(), _WORK_S)


async def test_closing_a_pool_whose_browsers_each_hold_such_a_page_takes_one_browsers_close_not_their_sum() -> None:
    async with iframe_pool_pages(browsers=3) as (pool, pages):
        for page in pages:
            await _stall_the_registration(page)

        assert await _returns_within(pool.shutdown(), _WORK_S)
