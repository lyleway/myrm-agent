"""The takeover trace read from a real Chromium tab through the harness snapshot.

The unit tests of the trace replace the harness snapshot with a mock that accepts any arguments, so a snapshot whose
signature or result moved on would only show up as a trace that is silently empty. These run the real call.
Run with: `pytest -m e2e tests/integration/test_vnc_takeover_trace_real_browser.py`.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from myrm_agent_harness.toolkits.browser.pool import ContextType, GlobalBrowserPool
from myrm_agent_harness.toolkits.browser.session import BrowserSession
from patchright.async_api import Page, async_playwright

import app.api.webui.vnc_routes as vnc_routes

pytestmark = pytest.mark.e2e

_BUTTON = 'button "Continue"'


@pytest.fixture
async def agent_tab() -> AsyncIterator[tuple[BrowserSession, Page]]:
    """The tab an Agent has open, in a real Chromium."""
    async with async_playwright() as playwright:
        if not Path(playwright.chromium.executable_path).exists():
            pytest.skip("Chromium is not installed for patchright")
    pool = GlobalBrowserPool(max_browsers=1)
    session = BrowserSession(pool, ContextType.AGENT, auto_dismiss_consent=False)
    try:
        await session.new_tab()
        page = session.get_active_page()
        await page.set_content("<h1>Verify you are human</h1><button>Continue</button>")
        yield session, page
    finally:
        await session.close()
        await pool.shutdown()


def _gateway_of(session: BrowserSession) -> SimpleNamespace:
    return SimpleNamespace(get_first_active_browser_session=lambda: session)


async def test_the_trace_reads_the_tab_the_agent_left(agent_tab: tuple[BrowserSession, Page]) -> None:
    session, page = agent_tab

    with patch("app.services.agent.gateway.get_agent_gateway", return_value=_gateway_of(session)):
        tree, url = await vnc_routes._capture_page_state()

    assert _BUTTON in tree
    assert url == page.url


async def test_takeover_start_keeps_that_state_for_the_hand_back(
    agent_tab: tuple[BrowserSession, Page], monkeypatch: pytest.MonkeyPatch
) -> None:
    session, page = agent_tab
    monkeypatch.setattr(vnc_routes, "_pre_takeover_snapshot", "")
    monkeypatch.setattr(vnc_routes, "_pre_takeover_url", "")
    monkeypatch.setattr(vnc_routes, "_takeover_start_time", 0.0)

    with patch("app.services.agent.gateway.get_agent_gateway", return_value=_gateway_of(session)):
        await vnc_routes._on_takeover_start("captcha")

    assert _BUTTON in vnc_routes._pre_takeover_snapshot
    assert vnc_routes._pre_takeover_url == page.url
