"""Unit tests of the single exit to page screenshots: bounded wait, one call per page, masks, error mapping."""

from __future__ import annotations

import asyncio
import gc
import logging
from collections.abc import Callable
from typing import TYPE_CHECKING, Literal, cast

import pytest
from patchright.async_api import TimeoutError as PlaywrightTimeoutError

from myrm_agent_harness.toolkits.browser.exceptions import BrowserSessionError
from myrm_agent_harness.toolkits.browser.utils.page_health import PageUnresponsiveError
from myrm_agent_harness.toolkits.browser.utils.page_screenshot import (
    ScreenshotUnavailableError,
    capture_page_screenshot,
)
from myrm_agent_harness.toolkits.browser.utils.selectors import PASSWORD_FIELD_SELECTOR

if TYPE_CHECKING:
    from patchright.async_api import Page

_IMAGE = b"\x89PNG-image"
_SHORT_S = 0.05
_LONG_S = 30.0
_WAIT_S = 5.0  # wall-clock ceiling for events that must happen at once, generous for a loaded machine


class _ScreenshotPage:
    """Page double whose screenshot call can be held, delayed or failed, and which records how it was asked."""

    def __init__(self, *, held: bool = False, outcome: BaseException | None = None) -> None:
        self.calls: list[dict[str, object]] = []
        self.selectors: list[str] = []
        self.cancelled = 0
        self.in_flight = 0
        self.max_in_flight = 0
        self._outcome = outcome
        self._gate = asyncio.Event()
        if not held:
            self._gate.set()

    def locator(self, selector: str) -> str:
        self.selectors.append(selector)
        return f"locator:{selector}"

    def release(self, outcome: BaseException | None = None) -> None:
        """Let every held call return; ``outcome`` replaces the result of the calls still to finish."""
        self._outcome = outcome
        self._gate.set()

    async def screenshot(self, **options: object) -> bytes:
        self.calls.append(options)
        self.in_flight += 1
        self.max_in_flight = max(self.max_in_flight, self.in_flight)
        try:
            await self._gate.wait()
            if self._outcome is not None:
                raise self._outcome
            return _IMAGE
        except asyncio.CancelledError:
            self.cancelled += 1
            raise
        finally:
            self.in_flight -= 1

    async def settled(self) -> None:
        """Wait until no call is in flight and the exit has had the loop turn it frees the page's slot in."""
        async with asyncio.timeout(_WAIT_S):
            while self.in_flight:
                await asyncio.sleep(0)
        await asyncio.sleep(0)


def _capture(page: _ScreenshotPage, *, budget_s: float = _LONG_S, mask_passwords: bool = True) -> asyncio.Future[bytes]:
    return asyncio.ensure_future(
        capture_page_screenshot(cast("Page", page), budget_s=budget_s, mask_passwords=mask_passwords)
    )


async def _until(condition: Callable[[], bool]) -> None:
    """Let the loop run until ``condition`` holds."""
    async with asyncio.timeout(_WAIT_S):
        while not condition():
            await asyncio.sleep(0)


async def _refused_at_once(page: _ScreenshotPage) -> None:
    """A request with a long budget must be refused now; queued behind the unanswered call it would wait it out."""
    async with asyncio.timeout(_WAIT_S):
        with pytest.raises(ScreenshotUnavailableError, match="earlier screenshot"):
            await _capture(page, budget_s=_LONG_S)


class TestCaptureOptions:
    @pytest.mark.parametrize(("image_type", "quality"), [("png", None), ("jpeg", 50)])
    async def test_returns_the_image_and_passes_the_options_on(
        self, image_type: Literal["png", "jpeg"], quality: int | None
    ) -> None:
        page = _ScreenshotPage()

        image = await capture_page_screenshot(cast("Page", page), budget_s=2.0, image_type=image_type, quality=quality)

        assert image == _IMAGE
        [options] = page.calls
        assert options["type"] == image_type
        assert options["quality"] == quality
        assert options["full_page"] is False
        assert options["mask"] == [f"locator:{PASSWORD_FIELD_SELECTOR}"]
        timeout_ms = cast("float", options["timeout"])
        assert 0 < timeout_ms <= 2000  # the driver's own timeout frees a slow but alive page

    async def test_unmasked_capture_paints_over_nothing(self) -> None:
        page = _ScreenshotPage()

        await _capture(page, mask_passwords=False)

        assert page.calls[0]["mask"] is None
        assert page.selectors == []

    @pytest.mark.parametrize("budget_s", [0.0, -1.0])
    async def test_a_non_positive_budget_is_refused_before_the_page_is_touched(self, budget_s: float) -> None:
        page = _ScreenshotPage()

        with pytest.raises(ValueError, match="budget_s"):
            await _capture(page, budget_s=budget_s)

        assert page.calls == []


class TestStalledPage:
    async def test_fails_within_the_budget_and_never_cancels_the_call(self) -> None:
        page = _ScreenshotPage(held=True)

        with pytest.raises(ScreenshotUnavailableError, match="No screenshot within"):
            await _capture(page, budget_s=_SHORT_S)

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
        page = _ScreenshotPage(held=True)
        with pytest.raises(ScreenshotUnavailableError):
            await _capture(page, budget_s=_SHORT_S)

        await _refused_at_once(page)

        assert len(page.calls) == 1
        page.release()
        await page.settled()

    async def test_serves_the_page_again_once_the_call_is_answered(self) -> None:
        page = _ScreenshotPage(held=True)
        with pytest.raises(ScreenshotUnavailableError):
            await _capture(page, budget_s=_SHORT_S)
        page.release()
        await page.settled()

        assert await _capture(page, budget_s=2.0) == _IMAGE
        assert len(page.calls) == 2

    async def test_a_cancelled_caller_leaves_the_call_running_and_the_page_marked(self) -> None:
        page = _ScreenshotPage(held=True)
        caller = _capture(page)
        await _until(lambda: page.in_flight == 1)

        caller.cancel()
        with pytest.raises(asyncio.CancelledError):
            await caller

        assert page.cancelled == 0
        await _refused_at_once(page)
        page.release()
        await page.settled()
        assert await _capture(page, budget_s=2.0) == _IMAGE

    async def test_each_page_has_its_own_slot(self) -> None:
        stalled, healthy = _ScreenshotPage(held=True), _ScreenshotPage()
        with pytest.raises(ScreenshotUnavailableError):
            await _capture(stalled, budget_s=_SHORT_S)

        assert await _capture(healthy, budget_s=2.0) == _IMAGE

        stalled.release()
        await stalled.settled()


class TestHealthyConcurrency:
    async def test_a_concurrent_request_waits_for_the_call_in_flight_then_takes_its_own(self) -> None:
        page = _ScreenshotPage(held=True)
        first = _capture(page)
        await _until(lambda: page.in_flight == 1)
        second = _capture(page)
        await asyncio.sleep(_SHORT_S)  # long enough for the second request to have started its own call, if it would

        assert not first.done()
        assert not second.done()
        assert len(page.calls) == 1  # the second request queued instead of overlapping the first
        page.release()

        assert await asyncio.gather(first, second) == [_IMAGE, _IMAGE]
        assert len(page.calls) == 2
        assert page.max_in_flight == 1

    async def test_a_request_out_of_budget_while_waiting_fails_without_marking_the_healthy_call(self) -> None:
        page = _ScreenshotPage(held=True)
        owner = _capture(page)
        await _until(lambda: page.in_flight == 1)

        with pytest.raises(ScreenshotUnavailableError, match="earlier screenshot"):
            await _capture(page, budget_s=_SHORT_S)

        patient = _capture(page)  # the call in flight is not stalled, so a patient request still waits for it
        await asyncio.sleep(_SHORT_S)
        assert not patient.done()
        page.release()
        assert await owner == _IMAGE
        assert await patient == _IMAGE


class TestErrorMapping:
    @pytest.mark.parametrize(
        "timeout", [PlaywrightTimeoutError("Page.screenshot: Timeout 50ms exceeded"), TimeoutError()]
    )
    async def test_a_driver_timeout_is_unavailable_and_frees_the_page(self, timeout: BaseException) -> None:
        page = _ScreenshotPage(outcome=timeout)

        with pytest.raises(ScreenshotUnavailableError) as raised:
            await _capture(page, budget_s=2.0)

        assert raised.value.__cause__ is timeout
        page.release()
        assert await _capture(page, budget_s=2.0) == _IMAGE  # the driver answered, so the page is not marked

    async def test_any_other_error_propagates_unchanged_and_frees_the_page(self) -> None:
        failure = RuntimeError("Target page, context or browser has been closed")
        page = _ScreenshotPage(outcome=failure)

        with pytest.raises(RuntimeError) as raised:
            await _capture(page, budget_s=2.0)

        assert raised.value is failure
        page.release()
        assert await _capture(page, budget_s=2.0) == _IMAGE

    async def test_the_failure_of_a_call_nobody_waits_for_is_read(self, caplog: pytest.LogCaptureFixture) -> None:
        page = _ScreenshotPage(held=True)
        with pytest.raises(ScreenshotUnavailableError):
            await _capture(page, budget_s=_SHORT_S)

        with caplog.at_level(logging.ERROR, logger="asyncio"):
            page.release(RuntimeError("Target closed"))
            await page.settled()
            gc.collect()

        assert [record.getMessage() for record in caplog.records if record.name == "asyncio"] == []
