"""Doubles for the TabController unit tests: a page, and a controller over a pool that launches nothing.

[INPUT]
- myrm_agent_harness.toolkits.browser.session.tab_controller::TabController, TabHandle (POS: the controller the doubles feed)
- myrm_agent_harness.toolkits.browser.pool::ContextType (POS: the context kind a controller is built for)

[OUTPUT]
- make_mock_page: a lightweight mock Page (open, with a URL, awaitable close and bring_to_front)
- make_mock_tc: a TabController over a mock pool, so no browser is started
- add_mock_tab: a mock tab injected straight into a controller and made active

[POS]
Shared by test_tab_controller_comprehensive.py and test_tab_controller_callbacks.py.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

from myrm_agent_harness.toolkits.browser.pool import ContextType
from myrm_agent_harness.toolkits.browser.session.tab_controller import TabController, TabHandle


def make_mock_page(url: str = "about:blank") -> MagicMock:
    """Create a lightweight mock Page for popup tests; it does not record video unless a test sets `video`."""
    page = MagicMock()
    page.url = url
    page.video = None
    page.is_closed = MagicMock(return_value=False)
    page.close = AsyncMock()
    page.bring_to_front = AsyncMock()
    page.on = MagicMock()
    return page


def make_mock_tc() -> TabController:
    """Create a TabController with a mock pool (no real browser)."""
    pool = MagicMock()
    pool.release_page = AsyncMock()
    tc = TabController(pool, ContextType.CRAWL)
    return tc


async def add_mock_tab(tc: TabController, context_key: str = "default") -> str:
    """Inject a mock tab directly into the controller."""
    page = make_mock_page()
    tab_id = f"tab{tc._tab_counter}"
    tc._tab_counter += 1
    handle = TabHandle(page=page, tab_id=tab_id, context_key=context_key)
    tc._tabs[tab_id] = handle
    tc._active_tab_id = tab_id
    return tab_id
