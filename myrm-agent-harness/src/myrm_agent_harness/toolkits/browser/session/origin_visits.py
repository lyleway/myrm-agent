"""Origins whose top-level documents a browser context has loaded since the session's stored copy reached it.

[INPUT]
- storage_state::origin_of (POS: web origin of a URL)
- patchright.async_api::BrowserContext, Frame, Page (POS: the context and its pages, whose navigations are reported)

[OUTPUT]
- OriginVisitLog: membership of the origins loaded in one context; note, forget and watch_page
- track_origin_visits(context) -> None: start the log of a context before it opens its first page
- origin_visit_log(context) -> OriginVisitLog: the log of a context that track_origin_visits started

[POS]
A context holds localStorage for an origin only through documents of that origin, and a logout leaves the origin empty,
so storage_state cannot tell "never loaded" from "logged out". The session writes an origin's live localStorage back to
the vault only when this log says a document of the origin has loaded since the stored copy was installed; otherwise
the stored copy stands.
"""

from __future__ import annotations

import weakref
from typing import TYPE_CHECKING

from .storage_state import origin_of

if TYPE_CHECKING:
    from patchright.async_api import BrowserContext, Frame, Page


class OriginVisitLog:
    """The origins loaded in one browser context since the stored copy of each was installed."""

    def __init__(self) -> None:
        self._origins: set[str] = set()

    def __contains__(self, origin: object) -> bool:
        return origin in self._origins

    def watch_page(self, page: Page) -> None:
        """Record the top-level documents that *page* commits, the one it has already committed included.

        A popup opened straight at its URL can commit its document before the page event reaches this log, so no
        navigation event arrives for it; the main frame already reports the committed URL. A failed navigation reports
        an error page, which has no web origin.
        """
        page.on("framenavigated", self._note_top_document)
        self._note_top_document(page.main_frame)

    def note(self, origin: str) -> None:
        """Record that a document of *origin* has loaded (or has received the stored copy) in the context."""
        self._origins.add(origin)

    def forget(self, origin: str) -> None:
        """Record that the stored copy of *origin* was installed: only documents loaded after this count as loaded.

        A document loaded before the install holds the origin's storage as it was then, not the stored copy.
        """
        self._origins.discard(origin)

    def _note_top_document(self, frame: Frame) -> None:
        # Only top-level documents count: the session saves the storage of the origin its page is on.
        if frame.parent_frame is None:
            origin = origin_of(frame.url)
            if origin is not None:
                self.note(origin)


_LOGS: weakref.WeakKeyDictionary[BrowserContext, OriginVisitLog] = weakref.WeakKeyDictionary()


def track_origin_visits(context: BrowserContext) -> None:
    """Start the origin log of *context*. Call it before the context opens its first page, so no navigation is missed."""
    # A second log would replace the first while the pages already open keep feeding the first one: refuse instead.
    if context in _LOGS:
        raise RuntimeError("Origin visits are already tracked for this browser context")
    log = OriginVisitLog()
    _LOGS[context] = log
    context.on("page", log.watch_page)


def origin_visit_log(context: BrowserContext) -> OriginVisitLog:
    """The origin log of *context*.

    Raises:
        RuntimeError: The browser pool did not create *context*, so its navigations were never logged.
    """
    log = _LOGS.get(context)
    if log is None:
        raise RuntimeError("Origin visits are logged only for browser contexts created by the browser pool")
    return log
