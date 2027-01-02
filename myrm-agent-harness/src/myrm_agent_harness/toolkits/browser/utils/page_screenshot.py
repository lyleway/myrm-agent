"""The single exit to ``Page.screenshot``: time-bounded, one call in flight per page, passwords masked in every frame.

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
Single exit to ``Page.screenshot`` (``tests/architecture/test_browser_screenshot_single_exit.py`` pins it). A page with
a cross-site iframe stuck in a script loop usually answers a screenshot only after about 150 s, whatever the call's
``timeout`` says, and cancelling the call waits for that same answer. The call is never cancelled: the caller stops
waiting after its budget while the call runs on. A later request on that page waits for the call within its own budget
while the caller still waits, and fails at once when that caller has given up (budget spent or cancelled), instead of
queueing. A call the driver ends at its own timeout leaves nothing unanswered, so the next request starts afresh.

Password fields are masked in the page's document and in every frame of it: the driver resolves a mask only in the
document its locator was made for, and the overlay of a frame in another process reaches the image only when the top
document is redrawn by the same call, so the page's ``head``, which paints nothing, is masked as well. The boxes of the
page's embedded frames (iframe, frame, object, embed, fencedframe) are masked too, whatever they show: an overlay in the
top document always covers a frame's box, whereas a cross-site frame's own overlay does not reliably reach the image.
The driver resolves a box when it takes the image, so a frame attached after the listing is covered by its box. A frame
that goes away between listing the frames and the driver resolving their masks (it detaches, or the process of a
cross-site frame closes) fails the whole call. A repeat therefore names no frame: its masks are the page's own password
fields, its head and the boxes, which no frame going away can fail. A fresh listing would be failed by the next frame to
go away, so a churn that outlasts an attempt would never let one through. The repeat is the last attempt: a repeat that
meets a frame going away again gives up, so no image leaves a page without its masks.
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
    from patchright.async_api import Locator, Page

logger = logging.getLogger(__name__)

# The elements of the top document that host a nested browsing context: the boxes a frame's content is seen through.
# An object or an embed holds a document of its own just as an iframe does, so its box hides a cross-site frame too.
# A fencedframe hosts a document the same way, so it is boxed as well.
_EMBEDDED_FRAMES_SELECTOR = "iframe, frame, object, embed, fencedframe"

type _ImageType = Literal["png", "jpeg"]

# An image that rides along with an action (live view, verification baseline and result, action recording): the
# action's own result is worth more than the picture, so the picture is the first thing given up.
ATTACHED_BUDGET_S = 3.0
# An image somebody asked for (extract, takeover, vision fallback): worth waiting longer for.
REQUESTED_BUDGET_S = 10.0

# The driver reads a timeout of 0 as none, so a call that starts after its budget ran out still asks for one.
_MIN_TIMEOUT_MS = 1.0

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
    image_type: _ImageType = "png",
    quality: int | None = None,
) -> bytes:
    """Take the viewport screenshot of a page, waiting at most ``budget_s`` seconds for it.

    Args:
        page: The page to capture.
        budget_s: Seconds the caller may be kept waiting, a request that waits for an earlier one on the page included.
        image_type: Image format.
        quality: JPEG quality. Only with ``image_type="jpeg"``: the driver rejects it for PNG.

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

    request = _Request(asyncio.create_task(_take(page, deadline, image_type=image_type, quality=quality)))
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


async def _take(page: Page, deadline: float, *, image_type: _ImageType, quality: int | None) -> bytes:
    """Ask the driver for the image, masking the password fields of the page and of the frames it has.

    The first attempt masks every frame of a fresh listing. A frame that goes away under those masks fails the call, so
    its one repeat names no frame: the page's own document, its head and the boxes, which no frame going away can fail.
    A repeat that meets a frame going away again gives up with a missing image, so no attempt takes an unmasked one.
    """
    from patchright.async_api import Error as PlaywrightError

    loop = asyncio.get_running_loop()
    try:
        return await _screenshot(page, deadline, image_type=image_type, quality=quality, masks=_password_masks(page))
    except PlaywrightError as error:
        if not _frame_vanished(error, page):
            raise
        if deadline <= loop.time():
            raise TimeoutError("A frame went away under the masks and the budget ran out") from error
    # The repeat is the last attempt. It names no frame, so a frame going away cannot fail it; should the driver report
    # one anyway, the call gives up with a missing image rather than loop.
    try:
        return await _screenshot(
            page, deadline, image_type=image_type, quality=quality, masks=_page_document_masks(page)
        )
    except PlaywrightError as error:
        if _frame_vanished(error, page):
            raise TimeoutError("Frames kept going away under the repeat's masks") from error
        raise


async def _screenshot(
    page: Page, deadline: float, *, image_type: _ImageType, quality: int | None, masks: list[Locator]
) -> bytes:
    """One call to the driver, bounded by what is left of the budget."""
    loop = asyncio.get_running_loop()
    return await page.screenshot(
        type=image_type,
        quality=quality,
        full_page=False,
        mask=masks,
        # Frees a slow but alive page; a stalled one mostly ignores it, which is what the bounded wait is for.
        timeout=max(_MIN_TIMEOUT_MS, (deadline - loop.time()) * 1000),
    )


def _password_masks(page: Page) -> list[Locator]:
    """The masks of a first attempt: the password fields of every frame listed now, the head and the embedded boxes.

    The head is masked because the overlay of a frame in another process reaches the image only when the document
    embedding it is redrawn by the same call, and a mask on the head alone redraws the top document. The boxes are
    resolved when the driver takes the image, so they also cover a frame attached after the listing.
    """
    masks = [frame.locator(PASSWORD_FIELD_SELECTOR) for frame in page.frames]
    masks.append(page.locator("head"))
    masks.append(page.locator(_EMBEDDED_FRAMES_SELECTOR))
    return masks


def _page_document_masks(page: Page) -> list[Locator]:
    """The masks of a repeat: the page's own password fields, its head and the boxes of its embedded frames.

    No locator names a frame, so no frame going away fails the call. The boxes hide whatever their frames show, so every
    embedded frame of the page is covered by a mask box in the image.
    """
    return [page.locator(PASSWORD_FIELD_SELECTOR), page.locator("head"), page.locator(_EMBEDDED_FRAMES_SELECTOR)]


def _frame_vanished(error: Exception, page: Page) -> bool:
    """Whether the call failed because a frame it masks went away while the page itself stayed open.

    The driver reports a frame that detached as such, and the closing of the process of a cross-site frame as the
    target being closed. Closing the page reports the first of them too, so only a page that is still open tells a frame
    that went away from a page that did.
    """
    message = str(error)
    return not page.is_closed() and ("Frame was detached" in message or "has been closed" in message)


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
