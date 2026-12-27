"""Keeps the message loop of a Playwright driver's client running when the driver creates an object under a gone parent.

A call that is still unanswered when its page closes (the registration of the capture binding on a page whose
cross-site iframe is stuck in a script loop) is answered afterwards, and the driver creates the object that answer
carries under the page, which the client has already disposed. patchright's ``Connection.dispatch`` raises
``KeyError`` for that creation, and the exception ends the client's whole message loop: from then on no call on any
page of any browser that driver serves is answered although the driver is alive, so nothing raises and the launcher's
driver recovery never starts. The guard drops such a creation; the call that asked for it then fails inside the
library, because the object its answer names is missing.

[INPUT]
- patchright._impl._connection::Connection (POS: the client end of a driver connection; its ``dispatch`` is wrapped)

[OUTPUT]
- keep_message_loop_alive: installs the guard on the connections of every patchright driver of the process, once

[POS]
Called before a driver starts by the two places that keep one (``BrowserLauncher._ensure_playwright``, the extension
bridge of the server). Not covered: the driver Camoufox starts, whose client is the ``playwright`` package's (the
Firefox driver of the pinned build sent no such creation in the stuck-frame paths measured), and the doctor's launch
probe, which opens one blank page and registers no binding. It patches a library defect and is not needed once
``dispatch`` itself skips a creation whose parent it no longer has
(``tests/toolkits/browser/pool/test_driver_connection_guard.py`` fails then). The registry it reads,
``Connection._objects``, is private to patchright: a release that keeps its objects elsewhere leaves the guard without
effect and never fails a message. patchright is imported inside the function: it is an optional extra.
"""

from __future__ import annotations

import functools
import logging
from collections.abc import Callable
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from patchright._impl._connection import Connection
    from patchright._impl._helper import ParsedMessagePayload

logger = logging.getLogger(__name__)

type Dispatch = Callable[[Connection, ParsedMessagePayload], None]

# Marks the wrapper itself, so that installing twice (a second driver, a second launcher) wraps once.
_GUARDED = "_drops_creations_under_gone_parents"


def _parent_is_gone(connection: Connection, guid: str) -> bool:
    """Whether the client no longer holds ``guid``; False for a library that keeps its objects under another name."""
    objects = getattr(connection, "_objects", None)
    return objects is not None and guid not in objects


def _drop_creations_under_gone_parents(dispatch: Dispatch) -> Dispatch:
    @functools.wraps(dispatch)
    def guarded(connection: Connection, message: ParsedMessagePayload) -> None:
        # The guid of a creation is its parent's: the object being created is named in ``params``.
        if message.get("method") == "__create__" and _parent_is_gone(connection, message["guid"]):
            logger.info(
                "The driver created a %s under %s, which the client already disposed; the creation is dropped",
                message["params"]["type"],
                message["guid"],
            )
            return
        dispatch(connection, message)

    return guarded


def keep_message_loop_alive() -> None:
    """Install the guard on patchright's ``Connection.dispatch``, for the driver connections of this process, once."""
    from patchright._impl._connection import Connection

    dispatch = Connection.dispatch
    if getattr(dispatch, _GUARDED, False):
        return
    guarded = _drop_creations_under_gone_parents(dispatch)
    setattr(guarded, _GUARDED, True)
    # A callable type cannot name the method's parameters, so the types of the two do not line up.
    Connection.dispatch = guarded  # type: ignore[assignment]
