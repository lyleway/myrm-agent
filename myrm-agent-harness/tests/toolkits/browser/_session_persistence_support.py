"""Helpers shared by the session persistence tests: mock vault entries and contexts, and loopback origins.

The loopback origins are real HTTP servers on fresh ports. Each port is a separate origin on the same host, so a test
can tell one origin's localStorage from another's.
"""

from __future__ import annotations

import contextlib
import threading
from collections.abc import Iterator
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import AsyncMock, MagicMock

from myrm_agent_harness.toolkits.browser.pool import ContextType, GlobalBrowserPool
from myrm_agent_harness.toolkits.browser.session import BrowserSession
from myrm_agent_harness.toolkits.browser.session.origin_visits import track_origin_visits
from myrm_agent_harness.toolkits.browser.session_vault import SessionVault

EXAMPLE_ORIGIN = "https://example.com"

_PAGE_HTML = b"""<!DOCTYPE html>
<html>
<body>
    <h1>Session Persistence Integration</h1>
</body>
</html>
"""


@dataclass
class MockSessionEntry:
    """Mock SessionVault Entry"""

    storage_state: dict
    origin: str | None = None


def make_context(storage_state: dict, pages: list[MagicMock] | None = None) -> MagicMock:
    context = MagicMock()
    context.storage_state = AsyncMock(return_value=storage_state)
    context.add_cookies = AsyncMock()
    context.add_init_script = AsyncMock()
    context.pages = pages or []
    track_origin_visits(context)
    return context


class _QuietHandler(BaseHTTPRequestHandler):
    """Minimal handler that never writes access logs to keep output clean."""

    def log_message(self, _format: str, *_args: object) -> None:
        pass

    def do_GET(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(_PAGE_HTML)))
        self.end_headers()
        self.wfile.write(_PAGE_HTML)


@contextlib.contextmanager
def loopback_server() -> Iterator[str]:
    """Serve the minimal page on a fresh loopback port; each port is a separate origin on the same host."""
    server = ThreadingHTTPServer(("127.0.0.1", 0), _QuietHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        host, port = server.server_address
        yield f"http://{host}:{port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


async def plant_state(session: BrowserSession, origin: str) -> None:
    """Navigate and plant a cookie + localStorage entry on the page."""
    await session.new_tab(origin)
    await session.evaluate("document.cookie = 'integ_cookie=hello; path=/'")
    await session.evaluate("localStorage.setItem('integ_key', 'world')")


async def read_state(session: BrowserSession, origin: str) -> tuple[str, str]:
    """Navigate and read back cookie + localStorage from the page."""
    await session.navigate(origin)
    cookie = await session.evaluate("document.cookie")
    local = await session.evaluate("localStorage.getItem('integ_key')")
    return str(cookie), str(local)


async def save_login(
    browser_pool: GlobalBrowserPool, session_vault: SessionVault, origin: str, context_key: str
) -> None:
    """Plant the login on *origin* in a browser context of its own and save it to the vault."""
    planter = BrowserSession(
        browser_pool,
        ContextType.AGENT,
        context_key=context_key,
        session_vault=session_vault,
        allow_private_networks=True,
    )
    try:
        await plant_state(planter, origin)
        assert "Saved encrypted session" in await planter.save_session("127.0.0.1")
    finally:
        await planter.close()
