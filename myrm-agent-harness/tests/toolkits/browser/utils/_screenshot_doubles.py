"""Page doubles for the tests of the single screenshot exit: a screenshot call that can be held or failed.

[INPUT]
- toolkits.browser.utils.page_screenshot::capture_page_screenshot (POS: the exit the doubles are photographed through)

[OUTPUT]
- IMAGE, SHORT_S, LONG_S, WAIT_S: the image the doubles answer with and the time scales of the tests
- Frame, ScreenshotPage, SlowListingPage, ChurningFramesPage: the doubles
- MaskLocator: the locator double a mask is built from, with the ``count`` a password-field check asks
- capture: start a capture of a double
- until: let the loop run until a condition holds

[POS]
The doubles record how the exit asked the driver and let a test decide whether and when the call answers, which makes a
stalled, slow or failing page deterministic without a browser.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, cast

from patchright.async_api import Error as PlaywrightError

from myrm_agent_harness.toolkits.browser.utils.page_screenshot import capture_page_screenshot

if TYPE_CHECKING:
    from patchright.async_api import Page

IMAGE = b"\x89PNG-image"
SHORT_S = 0.05
LONG_S = 30.0
WAIT_S = 5.0  # wall-clock ceiling for events that must happen at once, generous for a loaded machine


class MaskLocator(str):
    """Locator double: its text is the mask the tests compare, and ``count`` answers like a Playwright locator's.

    ``answer`` is what ``count`` gives: a number of matching elements, or an error it raises.
    """

    def __new__(cls, text: str, answer: int | BaseException = 0) -> MaskLocator:
        locator = super().__new__(cls, text)
        locator.answer = answer
        return locator

    async def count(self) -> int:
        if isinstance(self.answer, BaseException):
            raise self.answer
        return self.answer


class Frame:
    """Frame double: its mask reads ``<name>:<selector>``; its password-field count is ``password_fields``."""

    def __init__(self, name: str, *, password_fields: int | BaseException = 0) -> None:
        self.name = name
        self._password_fields = password_fields

    def locator(self, selector: str) -> MaskLocator:
        return MaskLocator(f"{self.name}:{selector}", self._password_fields)


class ScreenshotPage:
    """Page double whose screenshot call can be held or failed, and which records how it was asked.

    A mask of the page itself reads ``page:<selector>``.
    """

    def __init__(
        self,
        *,
        held: bool = False,
        outcome: BaseException | None = None,
        frames: list[Frame] | None = None,
        closed: bool = False,
    ) -> None:
        self.calls: list[dict[str, object]] = []
        self.frame_reads = 0
        self.cancelled = 0
        self.in_flight = 0
        self.max_in_flight = 0
        self._frames = frames if frames is not None else [Frame("main")]
        self._outcome = outcome
        self._closed = closed
        self._gate = asyncio.Event()
        if not held:
            self._gate.set()

    @property
    def frames(self) -> list[Frame]:
        self.frame_reads += 1
        return self._frames

    def is_closed(self) -> bool:
        return self._closed

    def locator(self, selector: str) -> MaskLocator:
        return MaskLocator(f"page:{selector}")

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
            return IMAGE
        except asyncio.CancelledError:
            self.cancelled += 1
            raise
        finally:
            self.in_flight -= 1

    async def settled(self) -> None:
        """Wait until no call is in flight and the exit has had the loop turn it frees the page's slot in."""
        async with asyncio.timeout(WAIT_S):
            while self.in_flight:
                await asyncio.sleep(0)
        await asyncio.sleep(0)


class SlowListingPage(ScreenshotPage):
    """Listing the frames blocks the loop for longer than the caller's budget, as a busy process would."""

    @property
    def frames(self) -> list[Frame]:
        time.sleep(SHORT_S * 3)
        return super().frames


class ChurningFramesPage(ScreenshotPage):
    """Child frames that go away under each call that masks them, and a new one arrives in place of each.

    As the driver does, a call fails when a frame it masks is gone by then. The main frame and the page's own document
    never go away.
    """

    def __init__(self, *, frames: list[Frame]) -> None:
        super().__init__(frames=frames)
        self._arrivals = 0

    async def screenshot(self, **options: object) -> bytes:
        self.calls.append(options)
        for mask in cast("list[MaskLocator]", options.get("mask") or []):
            frame = str(mask).partition(":")[0]
            if frame not in ("main", "page"):
                self._replace(frame)
                raise PlaywrightError("Page.screenshot: Frame was detached")
        return IMAGE

    def _replace(self, gone: str) -> None:
        self._arrivals += 1
        self._frames[:] = [frame for frame in self._frames if frame.name != gone] + [Frame(f"child{self._arrivals}")]


def capture(page: ScreenshotPage, *, budget_s: float = LONG_S, mask_passwords: bool = True) -> asyncio.Future[bytes]:
    return asyncio.ensure_future(
        capture_page_screenshot(cast("Page", page), budget_s=budget_s, mask_passwords=mask_passwords)
    )


async def until(condition: Callable[[], bool]) -> None:
    """Let the loop run until ``condition`` holds."""
    async with asyncio.timeout(WAIT_S):
        while not condition():
            await asyncio.sleep(0)
