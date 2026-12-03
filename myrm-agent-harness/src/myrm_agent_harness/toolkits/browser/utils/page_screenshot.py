"""The single exit to ``Page.screenshot``: time-bounded, one call in flight per page, passwords masked.

[INPUT]
- patchright.async_api::Page (POS: the page being captured)
- exceptions::BrowserSessionError (POS: base of ScreenshotUnavailableError)
- utils.selectors::PASSWORD_FIELD_SELECTOR (POS: the password fields every image that leaves a page masks)
- utils.timeout::is_timeout_error (POS: recognizes the builtin and the patchright timeout)

[OUTPUT]
- capture_page_screenshot: the image bytes of a page, or ScreenshotUnavailableError when none arrives within the budget
- ScreenshotUnavailableError: no image within the budget, or an earlier request on the page is still unanswered
- ATTACHED_BUDGET_S / REQUESTED_BUDGET_S: the two budgets a caller chooses from

[POS]
Single exit to ``Page.screenshot`` (``tests/architecture/test_browser_screenshot_single_exit.py`` pins it). A page
with a cross-site iframe stuck in a script loop answers a screenshot only after about 150 s, whatever the call's
``timeout`` says, and cancelling the call waits for that same answer. The call is therefore never cancelled: the
caller stops waiting after its budget while the call runs on. A later request on that page waits for the call within
its own budget while the call's caller still waits, and fails at once when that caller has given up (budget spent or
cancelled), instead of queueing behind a stalled call and stalling again.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, Literal
from weakref import WeakKeyDictionary

from ..exceptions import BrowserSessionError
from .selectors import PASSWORD_FIELD_SELECTOR
from .timeout import is_timeout_error

if TYPE_CHECKING:
    from patchright.async_api import Page

logger = logging.getLogger(__name__)

# An image that rides along with an action (live view, verification baseline and result, action recording): the
# action's own result is worth more than the picture, so the picture is the first thing given up.
ATTACHED_BUDGET_S = 3.0
# An image somebody asked for (extract, takeover, vision fallback): worth waiting longer for.
REQUESTED_BUDGET_S = 10.0

_UNANSWERED_HINT = "A frame on the page may be stuck. Read the page as text instead, or open another page."


class ScreenshotUnavailableError(BrowserSessionError):
    """A page gave no screenshot in time.

    Deliberately not a ``PageUnresponsiveError``: ``navigate()`` heals the tab on that class, and a page that only
    cannot be photographed (while its text still reads) is not worth closing.
    """


@dataclass(slots=True)
class _Request:
    task: asyncio.Task[bytes]
    # The caller that started it ran out of budget or was cancelled, so it is treated as stalled, not just slow.
    abandoned: bool = False


_IN_FLIGHT: WeakKeyDictionary[Page, _Request] = WeakKeyDictionary()


async def capture_page_screenshot(
    page: Page,
    *,
    budget_s: float,
    image_type: Literal["png", "jpeg"] = "png",
    quality: int | None = None,
    mask_passwords: bool = True,
) -> bytes:
    """Take the viewport screenshot of a page, waiting at most ``budget_s`` seconds for it.

    Args:
        page: The page to capture.
        budget_s: Seconds the caller may be kept waiting, a request that waits for an earlier one on the page included.
        image_type: Image format.
        quality: JPEG quality. Only with ``image_type="jpeg"``: the driver rejects it for PNG.
        mask_passwords: Paint over password fields. ``False`` only for an image shown solely to the person operating
            the page.

    Raises:
        ScreenshotUnavailableError: No image within the budget, or an earlier request on the page is stalled.
    """
    if budget_s <= 0:
        raise ValueError(f"budget_s must be positive, got {budget_s}")
    loop = asyncio.get_running_loop()
    deadline = loop.time() + budget_s

    await _wait_out_earlier_request(page, deadline)
    remaining_s = deadline - loop.time()
    if remaining_s <= 0:
        raise ScreenshotUnavailableError(f"The budget of {budget_s:g} s ran out waiting for an earlier screenshot.")

    request = _Request(
        asyncio.create_task(
            page.screenshot(
                type=image_type,
                quality=quality,
                full_page=False,
                mask=[page.locator(PASSWORD_FIELD_SELECTOR)] if mask_passwords else None,
                # Frees a slow but alive page; a stalled one ignores it, which is what the bounded wait is for.
                timeout=remaining_s * 1000,
            )
        )
    )
    _IN_FLIGHT[page] = request
    request.task.add_done_callback(partial(_settle, page, request))

    try:
        done, _ = await asyncio.wait({request.task}, timeout=remaining_s)
    except asyncio.CancelledError:
        request.abandoned = True
        raise
    if request.task not in done:
        request.abandoned = True
        logger.warning("No screenshot within %g s; later requests on this page fail until it is answered", budget_s)
        raise _no_image(budget_s)
    try:
        return request.task.result()
    except Exception as error:
        if is_timeout_error(error):
            raise _no_image(budget_s) from error
        raise


def _no_image(budget_s: float) -> ScreenshotUnavailableError:
    return ScreenshotUnavailableError(f"No screenshot within {budget_s:g} s. {_UNANSWERED_HINT}")


async def _wait_out_earlier_request(page: Page, deadline: float) -> None:
    """Wait for the request an earlier caller left on the page, unless it is stalled or the deadline arrives first."""
    loop = asyncio.get_running_loop()
    while (earlier := _IN_FLIGHT.get(page)) is not None:
        remaining_s = deadline - loop.time()
        if earlier.abandoned or remaining_s <= 0:
            logger.debug("Screenshot refused: an earlier request on this page is unanswered")
            raise ScreenshotUnavailableError(f"An earlier screenshot of this page is unanswered. {_UNANSWERED_HINT}")
        await asyncio.wait({earlier.task}, timeout=remaining_s)


def _settle(page: Page, request: _Request, task: asyncio.Task[bytes]) -> None:
    """Free the page's slot; read the outcome so an abandoned request's failure is not reported as never retrieved."""
    if _IN_FLIGHT.get(page) is request:
        del _IN_FLIGHT[page]
    if not task.cancelled():
        task.exception()
