"""Pin the layout size one E2E page runs at, for the length of a block.

``window.resizeTo`` does nothing in the shared Chrome, and the app takes its phone layout only below 1024 px, so a check that
needs that layout pins the page's size over a DevTools session of its own. The block holds that session open and lifts the
override on the way out, so a pinned size never reaches another page of the shared browser and never outlives the check that
asked for it.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import NamedTuple

from chrome_mcp.client import ChromeMcpClient, McpPage

from .devtools_session import DevToolsSession, page_devtools_session
from .reload import reload_mcp_page
from .wait_state import wait_for_state

_SIZE_JS = """(() => ({ width: window.innerWidth, height: window.innerHeight }))()"""

_BOOTED_JS = """((width, height) => ({
  ready: document.readyState === 'complete' && window.innerWidth === width && window.innerHeight === height,
  size: [window.innerWidth, window.innerHeight],
  state: document.readyState,
}))"""


class Viewport(NamedTuple):
    """A page's layout size in CSS pixels."""

    width: int
    height: int


# The screens a layout check runs on: the desktop window as the browser has it (no pinning), a typical phone (under the 600 px at
# which the toaster spans the screen and the 1024 px at which the app takes its phone layout) and the 320 px that WCAG 1.4.10
# asks content to reflow at without a sideways scroll.
SCREENS: tuple[tuple[str, Viewport | None], ...] = (
    ("desktop", None),
    ("phone", Viewport(390, 844)),
    ("narrow-phone", Viewport(320, 568)),
)


def _page_viewport(client: ChromeMcpClient, page: McpPage) -> Viewport:
    state = client.evaluate(page, _SIZE_JS, timeout_sec=15.0)
    assert isinstance(state, dict), state
    return Viewport(int(state["width"]), int(state["height"]))


def _pin_viewport(session: DevToolsSession, viewport: Viewport) -> None:
    # Mobile emulation stays off so the page lays out at exactly this width, whatever its viewport meta tag says.
    session.call(
        "Emulation.setDeviceMetricsOverride",
        {"width": viewport.width, "height": viewport.height, "deviceScaleFactor": 0, "mobile": False},
    )


@contextmanager
def emulated_viewport(client: ChromeMcpClient, page: McpPage, viewport: Viewport, *, page_url: str) -> Iterator[None]:
    """Run the block with ``page`` booted and laid out at ``viewport``; the page's own size is back when the block ends.

    The page is reloaded at ``page_url`` once the size is pinned, so the app starts at that size, as it does on a phone, instead
    of being resized after it booted for the desktop.
    """
    before = _page_viewport(client, page)
    with page_devtools_session(page) as session:
        _pin_viewport(session, viewport)
        try:
            reload_mcp_page(client, page, target_url=page_url, timeout_ms=90_000)
            # The reload can return before the new document is parsed; wait for it, at the pinned size (timing out says what size it had).
            wait_for_state(client, page, f"({_BOOTED_JS})({viewport.width}, {viewport.height})", timeout_sec=60.0)
            yield
        finally:
            session.call("Emulation.clearDeviceMetricsOverride", {})
    assert _page_viewport(client, page).width == before.width, "the page kept the pinned viewport"
