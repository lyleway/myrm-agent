"""The port of the frontend that serves this backend's pages.

[INPUT]
- os.environ::MYRM_DESKTOP_FRONTEND_PORT (POS: the port the desktop shell serves its WebView on)

[OUTPUT]
- DESKTOP_FRONTEND_PORT_ENV: the name of that variable
- desktop_frontend_port: the desktop shell's port, or None when it is absent or malformed
- PortSource: anything that knows the frontend's current port
- register_frontend_launcher: record the WebUI launcher as the source of the port
- frontend_port: the port a browser reaches the frontend on, or None when this process does not know it

[POS]
Single source for where the frontend listens. The desktop shell passes its port in the environment; the WebUI launcher
is asked each time, because it binds another port than the one it was given when that is taken, and a restart can move
it again. A process that runs neither (a split dev stack, a container) has no answer, and callers must treat None as
"unknown", not as a default port.
"""

from __future__ import annotations

import logging
import os
from typing import Protocol

logger = logging.getLogger(__name__)

DESKTOP_FRONTEND_PORT_ENV: str = "MYRM_DESKTOP_FRONTEND_PORT"


class PortSource(Protocol):
    @property
    def port(self) -> int: ...


_launcher: PortSource | None = None


def desktop_frontend_port() -> int | None:
    """The port the desktop shell passed, or None when it is absent, malformed or out of range."""
    raw = os.environ.get(DESKTOP_FRONTEND_PORT_ENV, "").strip()
    if not raw:
        return None
    try:
        port = int(raw)
    except ValueError:
        logger.warning("Ignoring invalid %s=%r", DESKTOP_FRONTEND_PORT_ENV, raw)
        return None
    if not 1 <= port <= 65535:
        logger.warning("Ignoring out-of-range %s=%r", DESKTOP_FRONTEND_PORT_ENV, raw)
        return None
    return port


def register_frontend_launcher(launcher: PortSource) -> None:
    """Make the WebUI launcher the source of the port; it wins over the environment because it reports what is listening."""
    global _launcher
    _launcher = launcher


def frontend_port() -> int | None:
    """The port the frontend of this process listens on, or None when this process does not know it."""
    if _launcher is not None:
        return _launcher.port
    return desktop_frontend_port()


__all__ = [
    "DESKTOP_FRONTEND_PORT_ENV",
    "PortSource",
    "desktop_frontend_port",
    "frontend_port",
    "register_frontend_launcher",
]
