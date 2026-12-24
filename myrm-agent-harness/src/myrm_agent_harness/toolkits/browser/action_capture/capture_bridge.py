"""The binding through which the capture script of a page reports to the engine that records it.

A page takes a binding name once and keeps it across navigations, so the binding belongs to the page and not to an
engine: every engine started on a page shares one registration, and the engine attached last receives the events.

The registration is a driver call that sends one ``Runtime.addBinding`` to every frame of the page, and a page with a
cross-site frame stuck in a script loop does not answer the one for that frame, while ``evaluate`` on the same page
still does. The call is never cancelled, because cancelling a driver call waits for the driver's answer again: the
caller stops waiting after its budget while the call runs on. Every later attempt waits for that same call, so an
answer that arrives late is used, and the second registration under the same name, which the driver refuses, is never
issued. A page that closes while the call is unanswered makes the driver answer it afterwards, and the patchright
client of the driver keeps its message loop running through that because of ``pool.driver_connection_guard``.

[INPUT]
- patchright.async_api::Page (POS: the page that gets the binding)
- exceptions::BrowserSessionError (POS: base of CaptureAttachTimeoutError)

[OUTPUT]
- attach_sink: make an engine's callback the receiver of a page's capture events
- detach_sink: stop routing a page's capture events to a callback
- CaptureAttachTimeoutError: the page did not answer the registration within the budget
- ATTACH_BUDGET_S: how long ``start`` waits for the registration

[POS]
Page-scoped half of ``ActionCaptureEngine`` (the engine is per recording, the binding per page). The registry is
weak on the page, so a closed page takes its bridge with it; the receiver is held until ``detach_sink``, which every
engine calls on ``stop``.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING
from weakref import WeakKeyDictionary

from ..exceptions import BrowserSessionError

if TYPE_CHECKING:
    from patchright.async_api import Page

logger = logging.getLogger(__name__)

type EventSink = Callable[[str], Awaitable[None]]

_BINDING_NAME = "__myrmCaptureCallback"

# A healthy page answers in milliseconds. The person who pressed record is waiting, so a page silent this long is
# reported as stuck rather than waited for.
ATTACH_BUDGET_S = 10.0

_UNANSWERED_HINT = "A frame on the page may be stuck. Try again once the page responds, or open another page."


class CaptureAttachTimeoutError(BrowserSessionError):
    """The page did not answer the registration of the capture binding in time; nothing was started."""


@dataclass
class _Bridge:
    """No ``slots``: the driver caches its wrapper of a bound method as an attribute of the method's instance."""

    sink: EventSink | None = None
    # The one registration this page ever gets; kept while it is unanswered so that no second one is issued.
    registration: asyncio.Task[None] | None = None

    async def dispatch(self, raw_json: str) -> None:
        """What the page calls: hand the event to the current receiver, drop it when there is none."""
        sink = self.sink
        if sink is not None:
            await sink(raw_json)

    async def ensure_registered(self, page: Page, budget_s: float) -> None:
        registration = self.registration
        if registration is None:
            registration = asyncio.create_task(self._register(page))
            registration.add_done_callback(self._settle)
            self.registration = registration
        done, _ = await asyncio.wait({registration}, timeout=budget_s)
        if not done:
            logger.warning("The page did not answer the capture registration within %g s", budget_s)
            raise CaptureAttachTimeoutError(
                f"The page did not accept the recording within {budget_s:g} s. {_UNANSWERED_HINT}"
            )
        registration.result()

    async def _register(self, page: Page) -> None:
        await page.expose_function(_BINDING_NAME, self.dispatch)

    def _settle(self, task: asyncio.Task[None]) -> None:
        """Forget a registration that failed, so the next attempt issues it again.

        Reads the outcome as well: the failure of a registration nobody waits for any more (the page closed after the
        caller gave up) is not reported as never retrieved.
        """
        if (task.cancelled() or task.exception() is not None) and self.registration is task:
            self.registration = None


_BRIDGES: WeakKeyDictionary[Page, _Bridge] = WeakKeyDictionary()


async def attach_sink(page: Page, sink: EventSink, *, budget_s: float) -> None:
    """Make ``sink`` the receiver of the capture events of ``page``, once the page has the binding.

    Raises:
        CaptureAttachTimeoutError: The page did not answer the registration within ``budget_s``.
    """
    bridge = _BRIDGES.setdefault(page, _Bridge())
    await bridge.ensure_registered(page, budget_s)
    bridge.sink = sink


def detach_sink(page: Page, sink: EventSink) -> None:
    """Stop routing the capture events of ``page`` to ``sink``; a receiver that replaced it is left alone."""
    bridge = _BRIDGES.get(page)
    if bridge is not None and bridge.sink == sink:
        bridge.sink = None
