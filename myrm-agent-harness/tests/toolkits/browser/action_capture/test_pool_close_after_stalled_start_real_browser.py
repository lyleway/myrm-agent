"""Real-Chromium behaviour of closing a page, and the pool that holds it, after a recording gave up starting on it.

A cross-site iframe that never answers leaves the registration of the capture binding (``expose_function``) unanswered,
and ``start`` gives up and leaves that call running. The driver then does not answer the close of the page either, and
cancelling an unanswered patchright call waits for the driver's answer again, so a close cancelled at its bound holds
the caller as long as a close without any bound. The page close and the pool shutdown go on after their bounds without
cancelling. The pages are those of ``_cross_site_iframes``. Run with:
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
from myrm_agent_harness.toolkits.browser.utils import page_health
from myrm_agent_harness.toolkits.browser.utils.page_health import close_page_bounded
from tests.toolkits.browser._browser_available import chromium_available
from tests.toolkits.browser._cross_site_iframes import iframe_pool_page, load_iframe

pytestmark = [
    pytest.mark.integration,
    pytest.mark.asyncio,
    pytest.mark.skipif(not chromium_available(), reason="Chromium not available"),
]

_BUDGET_S = 2.0
# What the call may spend besides its bound, on a machine that is not idle.
_WORK_S = 8.0
# Pages together (2 s), then the contexts and the browser of the browser the driver does not answer (5 s each).
_SHUTDOWN_S = 30.0


@pytest.fixture(autouse=True)
def short_budget(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(capture_engine, "ATTACH_BUDGET_S", _BUDGET_S)
    yield


async def _stall_the_registration(page: Page) -> None:
    await load_iframe(page, "stuck", "http://first.example/stuck")
    with pytest.raises(CaptureAttachTimeoutError):
        await ActionCaptureEngine(page).start()


async def _returns_within(call: Awaitable[None], seconds: float) -> bool:
    """Waits without cancelling: a cancelled call the driver does not answer would hold this test."""
    done, _ = await asyncio.wait({asyncio.ensure_future(call)}, timeout=seconds)
    return bool(done)


async def test_closing_a_page_whose_registration_is_unanswered_returns_within_its_bound() -> None:
    async with iframe_pool_page() as (_, page):
        await _stall_the_registration(page)
        started = time.monotonic()

        assert await _returns_within(close_page_bounded(page), page_health._CLOSE_TIMEOUT_S + _WORK_S)

        assert time.monotonic() - started < page_health._CLOSE_TIMEOUT_S + _WORK_S


async def test_closing_the_pool_that_holds_such_a_page_returns_within_the_bounds_of_its_close() -> None:
    async with iframe_pool_page() as (pool, page):
        await _stall_the_registration(page)

        assert await _returns_within(pool.shutdown(), _SHUTDOWN_S)
