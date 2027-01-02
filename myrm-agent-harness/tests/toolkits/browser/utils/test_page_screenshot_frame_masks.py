"""Unit tests of the masks of the single screenshot exit: one per frame, the page's head and the boxes of its embedded
frames; when a frame goes away, a repeat that names no frame."""

from __future__ import annotations

import asyncio
import time

import pytest
from patchright.async_api import Error as PlaywrightError

from myrm_agent_harness.toolkits.browser.utils.page_screenshot import ScreenshotUnavailableError
from myrm_agent_harness.toolkits.browser.utils.selectors import PASSWORD_FIELD_SELECTOR
from tests.toolkits.browser.utils._screenshot_doubles import (
    IMAGE,
    SHORT_S,
    ChurningFramesPage,
    Frame,
    ScreenshotPage,
    capture,
)

_DETACHED = "Page.screenshot: Frame was detached"
# The driver's words for the process of a cross-site frame closing under the masks (patchright's target-closed error).
_TARGET_CLOSED = "Page.screenshot: Target page, context or browser has been closed"
_FRAME_GONE = [_DETACHED, _TARGET_CLOSED]

_HEAD = "page:head"  # the mask of the page's own head, which redraws the top document
_PAGE_PASSWORD = f"page:{PASSWORD_FIELD_SELECTOR}"  # the password fields of the page's own document, all a repeat masks
# The boxes of the top document's embedded frames: the driver resolves them when it takes the image, whatever they hold.
_EMBEDDED_BOXES = "page:iframe, frame, object, embed, fencedframe"
_SETTLE_S = 0.1  # long enough for a call that is still running to show itself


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


class _FrameThenCrashPage(ScreenshotPage):
    """The first call loses a frame, and the repeat then meets a crashed renderer: a failure that is not a frame going away is not retried."""

    async def screenshot(self, **options: object) -> bytes:
        self.calls.append(options)
        if len(self.calls) == 1:
            self._frames.pop()
            raise PlaywrightError(_DETACHED)
        raise PlaywrightError("Page.screenshot: Target crashed")


class _SlowGoneFramePage(_GoneFramePage):
    """The driver call blocks the loop for longer than the caller's budget before it fails."""

    async def screenshot(self, **options: object) -> bytes:
        time.sleep(SHORT_S * 3)
        return await super().screenshot(**options)


class TestFrameMasks:
    async def test_every_frame_of_the_page_is_masked(self) -> None:
        page = ScreenshotPage(frames=[Frame("main"), Frame("child"), Frame("nested")])

        await capture(page)

        assert page.calls[0]["mask"] == [
            _password("main"),
            _password("child"),
            _password("nested"),
            _HEAD,
            _EMBEDDED_BOXES,
        ]

    @pytest.mark.parametrize("message", _FRAME_GONE)
    async def test_a_frame_that_goes_away_under_the_masks_costs_one_retry_over_the_page_document(
        self, message: str
    ) -> None:
        page = _GoneFramePage(frames=[Frame("main"), Frame("ad")], message=message)

        assert await capture(page, budget_s=2.0) == IMAGE

        first, second = (call["mask"] for call in page.calls)
        assert first == [_password("main"), _password("ad"), _HEAD, _EMBEDDED_BOXES]
        # The repeat names no frame. Its boxes cover the embedded frames the driver finds when it takes the image.
        assert second == [_PAGE_PASSWORD, _HEAD, _EMBEDDED_BOXES]

    @pytest.mark.parametrize("message", _FRAME_GONE)
    async def test_a_repeat_that_meets_a_frame_going_away_again_gives_up_and_never_takes_an_unmasked_image(
        self, message: str
    ) -> None:
        frames = [Frame("main"), Frame("a"), Frame("b"), Frame("c")]
        page = _GoneFramePage(frames=frames, message=message, gone=2)

        with pytest.raises(ScreenshotUnavailableError):
            await capture(page, budget_s=2.0)

        await asyncio.sleep(_SETTLE_S)
        assert len(page.calls) == 2  # the first attempt and its one repeat, and no attempt after them
        assert page.calls[-1]["mask"] == [_PAGE_PASSWORD, _HEAD, _EMBEDDED_BOXES]
        assert all(call["mask"] is not None for call in page.calls)
        assert await capture(page, budget_s=2.0) == IMAGE  # the page is free for the next caller

    @pytest.mark.parametrize("message", _FRAME_GONE)
    async def test_frames_that_keep_going_away_give_up_after_one_repeat_and_free_the_page(self, message: str) -> None:
        page = ScreenshotPage(outcome=PlaywrightError(message))

        with pytest.raises(ScreenshotUnavailableError):
            await capture(page, budget_s=2.0)

        await asyncio.sleep(_SETTLE_S)
        assert len(page.calls) == 2  # the first attempt and its one repeat
        page.release()
        assert await capture(page, budget_s=2.0) == IMAGE

    async def test_a_repeat_that_fails_for_another_reason_reaches_the_caller_unchanged(self) -> None:
        page = _FrameThenCrashPage(frames=[Frame("main"), Frame("ad")])

        with pytest.raises(PlaywrightError, match="Target crashed"):
            await capture(page, budget_s=2.0)

        assert len(page.calls) == 2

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


class TestIframeBoxes:
    async def test_the_boxes_of_the_embedded_frames_are_masked_whatever_the_frames_hold(self) -> None:
        page = ScreenshotPage(frames=[Frame("main"), Frame("child")])

        await capture(page)

        assert page.calls[0]["mask"] == [_password("main"), _password("child"), _HEAD, _EMBEDDED_BOXES]

    async def test_a_page_that_lists_no_child_frame_still_gets_the_embedded_boxes(self) -> None:
        # The driver resolves the boxes when it takes the image, so a cross-site password frame attached after the
        # listing is covered as well: the listing cannot decide which frames are there.
        page = ScreenshotPage(frames=[Frame("main")])

        await capture(page)

        assert page.calls[0]["mask"] == [_password("main"), _HEAD, _EMBEDDED_BOXES]


class TestOnlyAFrameThatWentAwayIsRetried:
    @pytest.mark.parametrize(
        ("message", "page_closed"),
        [
            (_DETACHED, True),
            (_TARGET_CLOSED, True),
            ("Page.screenshot: Target crashed", False),
        ],
        ids=["frame-of-a-closed-page", "closed-page", "crashed-renderer"],
    )
    async def test_any_other_failure_reaches_the_caller_unchanged_after_one_call(
        self, message: str, page_closed: bool
    ) -> None:
        failure = PlaywrightError(message)
        page = ScreenshotPage(outcome=failure, closed=page_closed)

        with pytest.raises(PlaywrightError) as raised:
            await capture(page, budget_s=2.0)

        assert raised.value is failure
        assert len(page.calls) == 1


class TestChurningChildFramesCannotFailTheRepeat:
    async def test_child_frames_that_keep_arriving_and_going_away_cannot_fail_the_repeat(self) -> None:
        # Churn that outlasts any listing: a repeat that lists the frames again meets a new child, and fails as well.
        page = ChurningFramesPage(frames=[Frame("main"), Frame("ad")])

        assert await capture(page, budget_s=2.0) == IMAGE

        assert len(page.calls) == 2
        assert page.calls[1]["mask"] == [_PAGE_PASSWORD, _HEAD, _EMBEDDED_BOXES]
