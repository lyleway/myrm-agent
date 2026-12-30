"""Unit tests of the masks of the single screenshot exit: one per frame and the page's head, repeated when a frame goes."""

from __future__ import annotations

import asyncio
import time

import pytest
from patchright.async_api import Error as PlaywrightError

from myrm_agent_harness.toolkits.browser.utils.page_screenshot import ScreenshotUnavailableError
from myrm_agent_harness.toolkits.browser.utils.selectors import PASSWORD_FIELD_SELECTOR
from tests.toolkits.browser.utils._screenshot_doubles import IMAGE, SHORT_S, Frame, ScreenshotPage, capture

_DETACHED = "Page.screenshot: Frame was detached"
# The driver's words for the process of a cross-site frame closing under the masks (patchright's target-closed error).
_TARGET_CLOSED = "Page.screenshot: Target page, context or browser has been closed"
_FRAME_GONE = [_DETACHED, _TARGET_CLOSED]

_HEAD = "page:head"  # the mask of the page's own head, which redraws the top document
_BUDGET_S = 0.2  # a handful of retries, so a loaded machine cannot turn it into a single call
_MAX_ATTEMPTS = 25  # retries without a pause between them would be thousands in the budget
_SETTLE_S = 0.1  # longer than the pause between retries, so a loop that outlived its budget has shown itself


def _password(frame: str) -> str:
    """The mask of the password fields of the frame of this name."""
    return f"{frame}:{PASSWORD_FIELD_SELECTOR}"


class _GoneFramePage(ScreenshotPage):
    """Each of the first ``gone`` calls fails because the last frame went away while the masks were resolved."""

    def __init__(self, *, frames: list[Frame], message: str, gone: int = 1) -> None:
        super().__init__(frames=frames)
        self._message = message
        self._gone = gone

    async def screenshot(self, **options: object) -> bytes:
        if len(self.calls) >= self._gone:
            return await super().screenshot(**options)
        self.calls.append(options)
        self._frames.pop()
        raise PlaywrightError(self._message)


class _SlowGoneFramePage(_GoneFramePage):
    """The driver call blocks the loop for longer than the caller's budget before it fails."""

    async def screenshot(self, **options: object) -> bytes:
        time.sleep(SHORT_S * 3)
        return await super().screenshot(**options)


class TestFrameMasks:
    async def test_every_frame_of_the_page_is_masked(self) -> None:
        page = ScreenshotPage(frames=[Frame("main"), Frame("child"), Frame("nested")])

        await capture(page)

        assert page.calls[0]["mask"] == [_password("main"), _password("child"), _password("nested"), _HEAD]

    @pytest.mark.parametrize("message", _FRAME_GONE)
    async def test_a_frame_that_goes_away_under_the_masks_costs_one_retry_over_a_fresh_listing(
        self, message: str
    ) -> None:
        page = _GoneFramePage(frames=[Frame("main"), Frame("ad")], message=message)

        assert await capture(page, budget_s=2.0) == IMAGE

        first, second = (call["mask"] for call in page.calls)
        assert first == [_password("main"), _password("ad"), _HEAD]
        assert second == [_password("main")]  # a page without frames has no other process to redraw for
        assert page.listings == 2

    async def test_frames_going_away_in_a_row_are_retried_until_the_call_gets_through(self) -> None:
        frames = [Frame("main"), Frame("a"), Frame("b"), Frame("c")]
        page = _GoneFramePage(frames=frames, message=_DETACHED, gone=3)

        assert await capture(page, budget_s=2.0) == IMAGE

        assert page.calls[-1]["mask"] == [_password("main")]
        assert len(page.calls) == 4
        assert page.listings == 4

    @pytest.mark.parametrize("message", _FRAME_GONE)
    async def test_frames_that_keep_going_away_give_up_with_the_budget_and_free_the_page(self, message: str) -> None:
        page = ScreenshotPage(outcome=PlaywrightError(message))

        with pytest.raises(ScreenshotUnavailableError):
            await capture(page, budget_s=_BUDGET_S)

        await asyncio.sleep(_SETTLE_S)
        attempts = len(page.calls)
        assert 1 < attempts <= _MAX_ATTEMPTS
        await asyncio.sleep(_SETTLE_S)
        assert len(page.calls) == attempts  # the retries stopped with the budget
        page.release()
        assert await capture(page, budget_s=2.0) == IMAGE

    async def test_a_caller_whose_budget_is_spent_gets_no_retry(self) -> None:
        page = ScreenshotPage(held=True)
        with pytest.raises(ScreenshotUnavailableError):
            await capture(page, budget_s=SHORT_S)

        page.release(PlaywrightError(_DETACHED))
        await page.settled()

        assert len(page.calls) == 1

    async def test_a_failure_that_outlasts_the_budget_is_a_missing_image_not_a_driver_error(self) -> None:
        page = _SlowGoneFramePage(frames=[Frame("main"), Frame("ad")], message=_DETACHED)

        with pytest.raises(ScreenshotUnavailableError):
            await capture(page, budget_s=SHORT_S)

        assert len(page.calls) == 1


_EMBEDDED_BOXES = (
    "page:iframe, frame"  # the iframe boxes of the top document, masked when a child frame holds a password
)


class TestIframeBoxes:
    async def test_a_child_frame_with_a_password_field_masks_the_iframe_boxes_of_the_top_document(self) -> None:
        page = ScreenshotPage(frames=[Frame("main"), Frame("child", password_fields=1)])

        await capture(page)

        assert page.calls[0]["mask"] == [_password("main"), _password("child"), _HEAD, _EMBEDDED_BOXES]

    async def test_a_child_frame_that_cannot_answer_is_taken_to_hold_a_password_field(self) -> None:
        page = ScreenshotPage(frames=[Frame("main"), Frame("ad", password_fields=PlaywrightError(_DETACHED))])

        assert await capture(page) == IMAGE

        assert page.calls[0]["mask"] == [_password("main"), _password("ad"), _HEAD, _EMBEDDED_BOXES]


class TestOnlyAFrameThatWentAwayIsRetried:
    @pytest.mark.parametrize(
        ("message", "page_closed", "masked"),
        [
            (_DETACHED, True, True),
            (_TARGET_CLOSED, True, True),
            ("Page.screenshot: Target crashed", False, True),
            (_DETACHED, False, False),
            (_TARGET_CLOSED, False, False),
        ],
        ids=["frame-of-a-closed-page", "closed-page", "crashed-renderer", "no-masks-detached", "no-masks-closed"],
    )
    async def test_any_other_failure_reaches_the_caller_unchanged_after_one_call(
        self, message: str, page_closed: bool, masked: bool
    ) -> None:
        failure = PlaywrightError(message)
        page = ScreenshotPage(outcome=failure, closed=page_closed)

        with pytest.raises(PlaywrightError) as raised:
            await capture(page, budget_s=2.0, mask_passwords=masked)

        assert raised.value is failure
        assert len(page.calls) == 1
