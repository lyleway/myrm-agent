"""Integration test — a document that commits while a stored copy is installed counts as loaded.

Real Chromium (patchright) and a real on-disk SessionVault, offline on loopback servers. The install registers the init
script, resets the origin log, then copies the stored storage into the open documents of the origin. A document whose
navigation lands between the registration and the reset must still count as loaded, or its login is not written back.

Run with: pytest -m integration tests/toolkits/browser/test_session_persistence_install_window_integration.py
"""

from __future__ import annotations

import pytest
from patchright.async_api import BrowserContext, Page

from myrm_agent_harness.toolkits.browser.pool import ContextType, GlobalBrowserPool
from myrm_agent_harness.toolkits.browser.session import BrowserSession
from myrm_agent_harness.toolkits.browser.session_vault import SessionVault
from myrm_agent_harness.toolkits.browser.utils.private_origins import private_origin_grants
from tests.toolkits.browser._session_persistence_support import loopback_server, save_login


@pytest.mark.integration
@pytest.mark.slow
@pytest.mark.asyncio
async def test_close_keeps_a_login_made_in_a_document_that_loaded_while_the_copy_was_installed(
    browser_pool: GlobalBrowserPool,
    session_vault: SessionVault,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A document that commits between the init-script registration and the origin-log reset still counts as loaded.

    The probe makes a document of the origin commit right after the registration. Its navigation is reported before the
    reset, which discards it, so the copy step must count it again; otherwise the close keeps the stored login over the
    login made in that document.
    """
    original_add_init_script = BrowserContext.add_init_script
    injected: list[Page] = []

    with loopback_server() as origin, loopback_server() as sibling:

        async def add_init_script_then_commit_origin(context: BrowserContext, script: str) -> None:
            await original_add_init_script(context, script)
            if "integ_key" in script and not injected:
                # The grant the popup test uses: a document of the origin opened directly is aborted without it.
                private_origin_grants(context).grant(origin)
                page = await context.new_page()
                injected.append(page)
                await page.goto(origin)

        await save_login(browser_pool, session_vault, origin, "integ-window-planter")
        monkeypatch.setattr(BrowserContext, "add_init_script", add_init_script_then_commit_origin)
        restorer = BrowserSession(
            browser_pool,
            ContextType.AGENT,
            session_vault=session_vault,
            auto_restore_domains=["127.0.0.1"],
            allow_private_networks=True,
        )
        try:
            await restorer.new_tab(sibling)
            assert len(injected) == 1, "the install never registered its init script"
            page = injected[0]
            assert await page.evaluate("localStorage.getItem('integ_key')") == "world"
            await page.evaluate("localStorage.setItem('integ_key', 'window-login')")
            await page.close()
        finally:
            await restorer.close()

    entry = await session_vault.load("127.0.0.1")
    assert entry is not None
    assert entry.storage_state["origins"] == [
        {"origin": origin, "localStorage": [{"name": "integ_key", "value": "window-login"}]},
    ]
