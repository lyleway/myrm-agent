"""The port of the frontend that serves this backend's pages.

[INPUT]
- os.environ::MYRM_DESKTOP_FRONTEND_PORT (POS: the loopback port the desktop shell serves its WebView on; CORS only)
- os.environ::MYRM_FRONTEND_DIST_DIR (POS: packaged SPA directory served by this Python process itself)
- register_frontend_port (POS: the WebUI process registers its own listening port)

[OUTPUT]
- DESKTOP_FRONTEND_PORT_ENV: the name of that variable
- desktop_frontend_port: the desktop WebView origin port, or None when it is absent or malformed
- register_frontend_port: record the port this process serves the SPA on
- find_available_port: prefer the requested port, else let the OS choose a free one for server startup
- frontend_port: the port a browser reaches the frontend on, or None when this process does not know it

[POS]
Single source for where the browser reaches the frontend. The desktop shell's WebView port is loopback-only and never
answers LAN or tunnel clients; browser access to a desktop sidecar goes to the Python server's own listen port. A WebUI
process serves the SPA and registers its port at startup, and a packaged Python server with MYRM_FRONTEND_DIST_DIR serves
it on its listen port. A split dev stack has no single backend-served frontend, so callers must treat None as "unknown".
"""

from __future__ import annotations

import logging
import os
import socket

logger = logging.getLogger(__name__)

DESKTOP_FRONTEND_PORT_ENV: str = "MYRM_DESKTOP_FRONTEND_PORT"

_registered_port: int | None = None


def _parse_port(raw: str) -> int | None:
    try:
        port = int(raw)
    except ValueError:
        logger.warning("Ignoring invalid %s=%r", DESKTOP_FRONTEND_PORT_ENV, raw)
        return None
    if not 1 <= port <= 65535:
        logger.warning("Ignoring out-of-range %s=%r", DESKTOP_FRONTEND_PORT_ENV, raw)
        return None
    return port


def desktop_frontend_port() -> int | None:
    """The port the desktop shell passed, or None when it is absent, malformed or out of range."""
    raw = os.environ.get(DESKTOP_FRONTEND_PORT_ENV, "").strip()
    if not raw:
        return None
    return _parse_port(raw)


def register_frontend_port(port: int) -> None:
    """Record the port the WebUI process serves the SPA on; it wins over the inherited environment."""
    global _registered_port
    if 1 <= port <= 65535:
        _registered_port = port
    else:
        logger.warning("Ignoring out-of-range frontend port %r", port)


def frontend_port() -> int | None:
    """The port a browser reaches this process's SPA on, or None when it does not serve one itself."""
    if _registered_port is not None:
        return _registered_port
    if not os.environ.get("MYRM_FRONTEND_DIST_DIR", "").strip():
        return None
    from app.server.runtime_dev_info import get_runtime_dev_info

    info = get_runtime_dev_info()
    if info["dev_mode"] == "standalone_webui":
        return info["listen_port"]
    return info["listen_port"] if info["listen_port"] > 0 else None


def find_available_port(preferred: int, host: str = "127.0.0.1") -> int:
    """Find an available port, preferring the given one."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind((host, preferred))
            return preferred
    except OSError:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind((host, 0))
            addr = s.getsockname()
            return int(addr[1])


__all__ = [
    "DESKTOP_FRONTEND_PORT_ENV",
    "desktop_frontend_port",
    "find_available_port",
    "frontend_port",
    "register_frontend_port",
]
