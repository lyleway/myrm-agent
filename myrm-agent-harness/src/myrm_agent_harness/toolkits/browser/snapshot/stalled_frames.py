"""Leaving the iframes that do not answer out of the browser's page-level ARIA capture.

[INPUT]
- patchright.async_api::Page, Frame, ElementHandle (POS: Patchright page, its frames and the element that holds a frame)

[OUTPUT]
- hidden_stalled_frames: async context manager that hides every iframe that does not answer for as long as the block
  runs, and yields how many it hid

[POS]
`aria_snapshot(mode="ai")` asks every iframe for its own part of the tree and waits for each of them until the call's
timeout, so one iframe whose renderer is stuck (an endless script, a document that never commits) fails the capture of a
page that is otherwise usable. Such an iframe cannot be skipped from outside, but an element that is not rendered is
not asked about, so the capture is repeated with the stuck iframes made `visibility: hidden` (no layout change, and
`aria-hidden` would not do: the AI snapshot keeps what is drawn) and their style is put back afterwards. Only a frame
that is stuck itself is hidden: when the page's own frame is stuck, nothing can be read at all.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from patchright.async_api import ElementHandle, Frame, Page

logger = logging.getLogger(__name__)

# A renderer that runs no script within this time is treated as stuck; a probe costs one round trip per frame.
_ANSWER_PATIENCE_S = 0.5
# An element that is not rendered is left out of the ARIA tree. The inline `visibility` it carried (value and priority)
# is returned so it can be put back; `important` wins over a page rule that says otherwise.
_HIDE = (
    "(el) => { const previous = [el.style.getPropertyValue('visibility'), el.style.getPropertyPriority('visibility')];"
    " el.style.setProperty('visibility', 'hidden', 'important'); return previous; }"
)
_SHOW = (
    "(el, previous) => previous[0] === '' ? el.style.removeProperty('visibility')"
    " : el.style.setProperty('visibility', previous[0], previous[1])"
)


async def _answers(frame: Frame) -> bool:
    """Whether the frame runs a script within the patience; a frame that went away has nothing to wait for."""
    try:
        await asyncio.wait_for(frame.evaluate("0"), _ANSWER_PATIENCE_S)
    except TimeoutError:
        return False
    except Exception:
        return True
    return True


async def _hide(frame: Frame) -> tuple[ElementHandle, list[str]] | None:
    """Hide the element that holds ``frame``; returns it with the style it carried, None when that is not possible."""
    try:
        owner = await asyncio.wait_for(frame.frame_element(), _ANSWER_PATIENCE_S)
        previous = await asyncio.wait_for(owner.evaluate(_HIDE), _ANSWER_PATIENCE_S)
    except Exception:
        return None
    return owner, previous


async def _show(owner: ElementHandle, previous: list[str]) -> None:
    try:
        await asyncio.wait_for(owner.evaluate(_SHOW, previous), _ANSWER_PATIENCE_S)
    except Exception:
        logger.debug("Could not put back the style of a frame that was left out of a snapshot", exc_info=True)
    with contextlib.suppress(Exception):
        await owner.dispose()


@asynccontextmanager
async def hidden_stalled_frames(page: Page) -> AsyncIterator[int]:
    """Hide the iframes that do not answer while the block runs; yields how many were hidden."""
    frames = [frame for frame in page.frames if not frame.is_detached()]
    verdicts = await asyncio.gather(*(_answers(frame) for frame in frames))
    stalled = [frame for frame, answered in zip(frames, verdicts, strict=True) if not answered]
    hidden: list[tuple[ElementHandle, list[str]]] = []
    if page.main_frame not in stalled:
        # A stuck frame inside a stuck frame is covered by hiding the outer one, whose holder lives in a frame that answers.
        outermost = [frame for frame in stalled if frame.parent_frame not in stalled]
        marked = await asyncio.gather(*(_hide(frame) for frame in outermost))
        hidden = [entry for entry in marked if entry is not None]
    if hidden:
        logger.warning("Snapshot left out %d iframe(s) that did not answer", len(hidden))
    try:
        yield len(hidden)
    finally:
        await asyncio.gather(*(_show(owner, previous) for owner, previous in hidden))
