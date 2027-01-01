"""Unit tests of the single exit to page screenshots: bounded wait, one call per page, error mapping."""

from __future__ import annotations

import asyncio
import gc
import logging
from typing import TYPE_CHECKING, Literal, cast

import pytest
from patchright.async_api import Error as PlaywrightError
from patchright.async_api import TimeoutError as PlaywrightTimeoutError

from myrm_agent_harness.toolkits.browser.exceptions import BrowserSessionError
from myrm_agent_harness.toolkits.browser.utils.page_health import PageUnresponsiveError
from myrm_agent_harness.toolkits.browser.utils.page_screenshot import (
    ScreenshotUnavailableError,
    capture_page_screenshot,
)
from myrm_agent_harness.toolkits.browser.utils.selectors import PASSWORD_FIELD_SELECTOR
from tests.toolkits.browser.utils._screenshot_doubles import (
    IMAGE,
    LONG_S,
    SHORT_S,
    WAIT_S,
    ScreenshotPage,
    SlowListingPage,
    capture,
    until,
)

if TYPE_CHECKING:
    from patchright.async_api import Page

# Shorter than the clock moves between two reads, so the budget is gone by the time the exit looks at it.
_SPENT_S = 1e-9


async def _refused_at_once(page: ScreenshotPage) -> None:
    """A request with a long budget must be refused now; queued behind the unanswered call it would wait it out."""
    async with asyncio.timeout(WAIT_S):
        with pytest.raises(ScreenshotUnavailableError, match="earlier screenshot"):
            await capture(page, budget_s=LONG_S)


class TestCaptureOptions:
    @pytest.mark.parametrize(("image_type", "quality"), [("png", None), ("jpeg", 50)])
    async def test_returns_the_image_and_passes_the_options_on(
        self, image_type: Literal["png", "jpeg"], quality: int | None
    ) -> None:
        page = ScreenshotPage()

        image = await capture_page_screenshot(cast("Page", page), budget_s=2.0, image_type=image_type, quality=quality)

        assert image == IMAGE
        [options] = page.calls
        assert options["type"] == image_type
        assert options["quality"] == quality
        assert options["full_page"] is False
        assert options["mask"] == [
            f"main:{PASSWORD_FIELD_SELECTOR}",
            "page:head",
            "page:iframe, frame, object, embed, fencedframe",
        ]
        timeout_ms = cast("float", options["timeout"])
        assert 0 < timeout_ms <= 2000  # the driver's own timeout frees a slow but alive page

    async def test_unmasked_capture_paints_over_nothing(self) -> None:
        page = ScreenshotPage()

        await capture(page, mask_passwords=False)

        assert page.calls[0]["mask"] is None
        assert page.frame_reads == 0

    async def test_a_call_that_starts_after_its_budget_ran_out_still_asks_for_a_timeout(self) -> None:
        page = SlowListingPage(held=True)
        with pytest.raises(ScreenshotUnavailableError):
            await capture(page, budget_s=SHORT_S)
        page.release()
        await page.settled()

        assert cast("float", page.calls[0]["timeout"]) > 0  # the driver reads 0 as no timeout

    @pytest.mark.parametrize("budget_s", [0.0, -1.0])
    async def test_a_non_positive_budget_is_refused_before_the_page_is_touched(self, budget_s: float) -> None:
        page = ScreenshotPage()

        with pytest.raises(ValueError, match="budget_s"):
            await capture(page, budget_s=budget_s)

        assert page.calls == []

    async def test_a_budget_spent_before_the_call_starts_asks_the_driver_for_nothing(self) -> None:
        page = ScreenshotPage()

        with pytest.raises(ScreenshotUnavailableError, match="ran out"):
            await capture(page, budget_s=_SPENT_S)

        assert page.calls == []


class TestStalledPage:
    async def test_fails_within_the_budget_and_never_cancels_the_call(self) -> None:
        page = ScreenshotPage(held=True)

        with pytest.raises(ScreenshotUnavailableError, match="No screenshot within"):
            await capture(page, budget_s=SHORT_S)

        # Cancelling a call on a wedged page waits for the driver's answer, so the call must run on instead.
        assert page.cancelled == 0
        assert page.in_flight == 1
        page.release()
        await page.settled()

    def test_is_not_a_page_unresponsive_error(self) -> None:
        # navigate() heals (closes) the tab on PageUnresponsiveError; a page that only cannot be photographed
        # still reads as text and must keep its tab.
        assert issubclass(ScreenshotUnavailableError, BrowserSessionError)
        assert not issubclass(ScreenshotUnavailableError, PageUnresponsiveError)

    async def test_later_requests_fail_at_once_while_the_call_is_unanswered(self) -> None:
        page = ScreenshotPage(held=True)
        with pytest.raises(ScreenshotUnavailableError):
            await capture(page, budget_s=SHORT_S)

        await _refused_at_once(page)

        assert len(page.calls) == 1
        page.release()
        await page.settled()

    async def test_serves_the_page_again_once_the_call_is_answered(self) -> None:
        page = ScreenshotPage(held=True)
        with pytest.raises(ScreenshotUnavailableError):
            await capture(page, budget_s=SHORT_S)
        page.release()
        await page.settled()

        assert await capture(page, budget_s=2.0) == IMAGE
        assert len(page.calls) == 2

    async def test_a_call_the_driver_answers_with_its_own_timeout_frees_the_page_for_a_call_of_its_own(self) -> None:
        page = ScreenshotPage(held=True)
        with pytest.raises(ScreenshotUnavailableError, match="No screenshot within"):
            await capture(page, budget_s=SHORT_S)

        page.release(PlaywrightTimeoutError("Page.screenshot: Timeout 50ms exceeded"))
        await page.settled()

        # Not refused for an unanswered earlier call: that call is over, so the next request is a call of its own.
        with pytest.raises(ScreenshotUnavailableError, match="No screenshot within"):
            await capture(page, budget_s=2.0)
        assert len(page.calls) == 2

    async def test_a_cancelled_caller_leaves_the_call_running_and_the_page_marked(self) -> None:
        page = ScreenshotPage(held=True)
        caller = capture(page)
        await until(lambda: page.in_flight == 1)

        caller.cancel()
        with pytest.raises(asyncio.CancelledError):
            await caller

        assert page.cancelled == 0
        await _refused_at_once(page)
        page.release()
        await page.settled()
        assert await capture(page, budget_s=2.0) == IMAGE

    async def test_each_page_has_its_own_slot(self) -> None:
        stalled, healthy = ScreenshotPage(held=True), ScreenshotPage()
        with pytest.raises(ScreenshotUnavailableError):
            await capture(stalled, budget_s=SHORT_S)

        assert await capture(healthy, budget_s=2.0) == IMAGE

        stalled.release()
        await stalled.settled()


class TestHealthyConcurrency:
    async def test_a_concurrent_request_waits_for_the_call_in_flight_then_takes_its_own(self) -> None:
        page = ScreenshotPage(held=True)
        first = capture(page)
        await until(lambda: page.in_flight == 1)
        second = capture(page)
        await asyncio.sleep(SHORT_S)  # long enough for the second request to have started its own call, if it would

        assert not first.done()
        assert not second.done()
        assert len(page.calls) == 1  # the second request queued instead of overlapping the first
        page.release()

        assert list(await asyncio.gather(first, second)) == [IMAGE, IMAGE]
        assert len(page.calls) == 2
        assert page.max_in_flight == 1

    async def test_a_request_out_of_budget_while_waiting_fails_without_marking_the_healthy_call(self) -> None:
        page = ScreenshotPage(held=True)
        owner = capture(page)
        await until(lambda: page.in_flight == 1)

        with pytest.raises(ScreenshotUnavailableError, match="earlier screenshot"):
            await capture(page, budget_s=SHORT_S)

        patient = capture(page)  # the call in flight is not stalled, so a patient request still waits for it
        await asyncio.sleep(SHORT_S)
        assert not patient.done()
        page.release()
        assert await owner == IMAGE
        assert await patient == IMAGE


class TestErrorMapping:
    @pytest.mark.parametrize(
        "timeout", [PlaywrightTimeoutError("Page.screenshot: Timeout 50ms exceeded"), TimeoutError()]
    )
    async def test_a_driver_timeout_is_unavailable_and_frees_the_page(self, timeout: BaseException) -> None:
        page = ScreenshotPage(outcome=timeout)

        with pytest.raises(ScreenshotUnavailableError) as raised:
            await capture(page, budget_s=2.0)

        assert raised.value.__cause__ is timeout
        assert len(page.calls) == 1  # a timeout is not a frame that went away, so there is no retry
        page.release()
        assert await capture(page, budget_s=2.0) == IMAGE  # the driver answered, so the page is not marked

    @pytest.mark.parametrize(
        "failure",
        [
            RuntimeError("Target page, context or browser has been closed"),
            PlaywrightError("Page.screenshot: Target crashed"),
        ],
    )
    async def test_any_other_error_propagates_unchanged_and_frees_the_page(self, failure: Exception) -> None:
        page = ScreenshotPage(outcome=failure)

        with pytest.raises(type(failure)) as raised:
            await capture(page, budget_s=2.0)

        assert raised.value is failure
        assert len(page.calls) == 1
        page.release()
        assert await capture(page, budget_s=2.0) == IMAGE

    async def test_the_failure_of_a_call_nobody_waits_for_is_read(self, caplog: pytest.LogCaptureFixture) -> None:
        page = ScreenshotPage(held=True)
        with pytest.raises(ScreenshotUnavailableError):
            await capture(page, budget_s=SHORT_S)

        with caplog.at_level(logging.ERROR, logger="asyncio"):
            page.release(RuntimeError("Target closed"))
            await page.settled()
            gc.collect()

        assert [record.getMessage() for record in caplog.records if record.name == "asyncio"] == []
