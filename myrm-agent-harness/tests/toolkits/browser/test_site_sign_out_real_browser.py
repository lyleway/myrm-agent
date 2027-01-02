"""Real-Chromium check that signing out of a website clears its login in a live context and leaves another origin's storage.

A login planted in a live context (cookie, localStorage and the sessionStorage of an open tab) is gone after
sign_out_of_contexts for its origin. The localStorage of another origin stays. Cookies are shared by host, so the other
port of the same host loses its cookie as well, which is how a browser sends it. Run with:
`pytest -m integration tests/toolkits/browser/test_site_sign_out_real_browser.py`.
"""

from __future__ import annotations

import pytest

from myrm_agent_harness.toolkits.browser.pool import ContextType, GlobalBrowserPool
from myrm_agent_harness.toolkits.browser.session import BrowserSession
from myrm_agent_harness.toolkits.browser.session.site_sign_out import sign_out_of_contexts
from tests.toolkits.browser._session_persistence_support import loopback_server, plant_state, read_state


@pytest.mark.integration
@pytest.mark.slow
@pytest.mark.asyncio
async def test_signing_out_clears_the_login_of_its_origin_and_keeps_the_storage_of_another_origin(
    browser_pool: GlobalBrowserPool, http_origin: str
) -> None:
    with loopback_server() as other_origin:
        session = BrowserSession(
            browser_pool, ContextType.AGENT, context_key="site-sign-out", allow_private_networks=True
        )
        try:
            await plant_state(session, http_origin)
            signed_in_tab = session.get_active_page()
            await signed_in_tab.evaluate("sessionStorage.setItem('integ_session', 'world')")
            await plant_state(session, other_origin)

            await sign_out_of_contexts(browser_pool.held_contexts(), http_origin)

            assert await read_state(session, http_origin) == ("", "None")
            assert await signed_in_tab.evaluate("sessionStorage.getItem('integ_session')") is None
            assert await read_state(session, other_origin) == ("", "world")
        finally:
            await session.close()
