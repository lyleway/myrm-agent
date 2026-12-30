"""Integration tests — localStorage is bound to the origin its login was made on, and close writes back by origin.

Real Chromium (patchright) and a real on-disk SessionVault, with no mocking of the browser or persistence path. The
origins are loopback servers on fresh ports, so the suite is fully offline.

1. localStorage is bound to the origin the login was made on: a sibling origin never enters the session, a session
   without a bound origin restores cookies only, a save from a page without an origin keeps the stored session, and
   close writes back under the bound origin
2. close writes the bound origin's live localStorage only once a document of that origin has loaded since the stored
   copy reached the context: an origin the session never opened keeps its stored login, a logout is written back, and
   a visit made before the restore does not count
3. a login made in a popup opened straight at the bound origin is written back once the popup has closed

Run with: pytest -m integration tests/toolkits/browser/test_session_persistence_origin_integration.py
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from myrm_agent_harness.toolkits.browser.pool import ContextType, GlobalBrowserPool
from myrm_agent_harness.toolkits.browser.session import BrowserSession
from myrm_agent_harness.toolkits.browser.session_vault import SessionVault
from myrm_agent_harness.toolkits.browser.session_vault.backends import FileVaultBackend
from myrm_agent_harness.toolkits.browser.session_vault.backends.file_backend import (
    load_or_create_key,
)
from myrm_agent_harness.toolkits.browser.utils.private_origins import private_origin_grants
from tests.toolkits.browser._session_persistence_support import loopback_server, plant_state, read_state


@pytest.fixture(scope="module")
def http_origin() -> Iterator[str]:
    """Threaded loopback HTTP server serving a minimal HTML page."""
    with loopback_server() as origin:
        yield origin


@pytest.fixture(scope="module")
async def browser_pool() -> GlobalBrowserPool:
    """Real browser pool — one Chromium, warmed up once for the whole module."""
    pool = GlobalBrowserPool(max_browsers=1)
    await pool.warmup(browsers=1, pages_per_context=2)
    yield pool
    await pool.shutdown()


@pytest.fixture
def vault_dir(tmp_path: Path) -> Path:
    return tmp_path / "session_vault"


@pytest.fixture
def vault_key(tmp_path: Path) -> bytes:
    return load_or_create_key(tmp_path / "vault.key")


@pytest.fixture
def session_vault(vault_dir: Path, vault_key: bytes) -> SessionVault:
    return SessionVault(FileVaultBackend(vault_dir), vault_key)


@pytest.mark.integration
@pytest.mark.slow
@pytest.mark.asyncio
async def test_only_the_origin_of_the_login_is_saved(
    browser_pool: GlobalBrowserPool,
    session_vault: SessionVault,
    http_origin: str,
) -> None:
    """localStorage of a sibling origin on the same host (another port) never enters the saved session."""
    session = BrowserSession(
        browser_pool,
        ContextType.AGENT,
        session_vault=session_vault,
        allow_private_networks=True,
    )
    with loopback_server() as sibling_origin:
        try:
            await plant_state(session, sibling_origin)
            await plant_state(session, http_origin)
            result = await session.save_session("127.0.0.1")
        finally:
            await session.close()

    assert f"from {http_origin}" in result
    entry = await session_vault.load("127.0.0.1")
    assert entry is not None
    assert entry.origin == http_origin
    assert [bucket["origin"] for bucket in entry.storage_state["origins"]] == [http_origin]


@pytest.mark.integration
@pytest.mark.slow
@pytest.mark.asyncio
async def test_session_without_a_bound_origin_restores_cookies_but_not_localstorage(
    browser_pool: GlobalBrowserPool,
    session_vault: SessionVault,
) -> None:
    """A session saved without an origin cannot say which site its localStorage belongs to, so only cookies return.

    The origin is a fresh server: the browser context is shared across sessions, so a module-wide origin could already
    hold the item from an earlier test and make the absence of an injection invisible.
    """
    with loopback_server() as origin:
        cookie = {
            "name": "legacy_cookie",
            "value": "legacy-restored",
            "domain": "127.0.0.1",
            "path": "/",
            "expires": -1,
            "httpOnly": False,
            "secure": False,
            "sameSite": "Lax",
        }
        await session_vault.save(
            "127.0.0.1",
            {
                "cookies": [cookie],
                "origins": [{"origin": origin, "localStorage": [{"name": "legacy_key", "value": "legacy-value"}]}],
            },
        )
        session = BrowserSession(
            browser_pool,
            ContextType.AGENT,
            session_vault=session_vault,
            allow_private_networks=True,
        )
        try:
            await session.new_tab("about:blank")
            restored = await session.restore_session("127.0.0.1")
            live_cookie, _ = await read_state(session, origin)
            local = await session.evaluate("localStorage.getItem('legacy_key')")
        finally:
            await session.close()

    assert "1 cookies, 0 localStorage items" in restored
    assert "not bound to an origin" in restored
    assert "legacy_cookie=legacy-restored" in live_cookie
    assert local == "None"  # evaluate returns str(value), and a missing key is None


@pytest.mark.integration
@pytest.mark.slow
@pytest.mark.asyncio
async def test_save_from_a_page_without_an_origin_keeps_the_stored_session(
    browser_pool: GlobalBrowserPool,
    session_vault: SessionVault,
    vault_dir: Path,
    http_origin: str,
) -> None:
    """A refused save leaves the stored session byte-for-byte as it was."""
    session = BrowserSession(
        browser_pool,
        ContextType.AGENT,
        session_vault=session_vault,
        allow_private_networks=True,
    )
    try:
        await plant_state(session, http_origin)
        assert "Saved encrypted session" in await session.save_session("127.0.0.1")
        enc_file = next(vault_dir.glob("*.enc"))
        stored = enc_file.read_bytes()

        await session.new_tab("about:blank")
        result = await session.save_session("127.0.0.1")
    finally:
        await session.close()

    assert result.startswith("Error:")
    assert enc_file.read_bytes() == stored


@pytest.mark.integration
@pytest.mark.slow
@pytest.mark.asyncio
async def test_close_writes_back_under_the_bound_origin_when_another_origin_is_open(
    browser_pool: GlobalBrowserPool,
    session_vault: SessionVault,
    http_origin: str,
) -> None:
    """A session closed while a sibling origin is open is written back from the origin it was bound to."""
    session = BrowserSession(
        browser_pool,
        ContextType.AGENT,
        session_vault=session_vault,
        auto_restore_domains=["127.0.0.1"],
        allow_private_networks=True,
    )
    with loopback_server() as sibling_origin:
        try:
            await plant_state(session, http_origin)
            await session.save_session("127.0.0.1")
            await session.evaluate("localStorage.setItem('integ_key', 'changed')")
            await session.navigate(sibling_origin)
        finally:
            await session.close()

    entry = await session_vault.load("127.0.0.1")
    assert entry is not None
    assert entry.origin == http_origin
    assert entry.storage_state["origins"] == [
        {"origin": http_origin, "localStorage": [{"name": "integ_key", "value": "changed"}]},
    ]


async def _save_login(
    browser_pool: GlobalBrowserPool,
    session_vault: SessionVault,
    origin: str,
    context_key: str,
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


@pytest.mark.integration
@pytest.mark.slow
@pytest.mark.asyncio
async def test_close_keeps_the_stored_login_of_a_bound_origin_the_session_never_opened(
    browser_pool: GlobalBrowserPool,
    session_vault: SessionVault,
) -> None:
    """A restored login survives a session that closes without ever opening its origin.

    The planting session uses a browser context of its own, and the origin is a fresh server, so nothing the restoring
    context holds for that origin came from the login itself.
    """
    with loopback_server() as origin, loopback_server() as sibling:
        await _save_login(browser_pool, session_vault, origin, "integ-never-opened-planter")
        restorer = BrowserSession(
            browser_pool,
            ContextType.AGENT,
            session_vault=session_vault,
            auto_restore_domains=["127.0.0.1"],
            allow_private_networks=True,
        )
        try:
            await restorer.new_tab(sibling)
        finally:
            await restorer.close()

    entry = await session_vault.load("127.0.0.1")
    assert entry is not None
    assert entry.origin == origin
    assert entry.storage_state["origins"] == [
        {"origin": origin, "localStorage": [{"name": "integ_key", "value": "world"}]},
    ]


@pytest.mark.integration
@pytest.mark.slow
@pytest.mark.asyncio
async def test_close_clears_the_stored_login_when_the_session_logged_out_of_its_origin(
    browser_pool: GlobalBrowserPool,
    session_vault: SessionVault,
) -> None:
    """A login the session cleared on its own origin is not restored again: the close writes the cleared origin back."""
    with loopback_server() as origin:
        await _save_login(browser_pool, session_vault, origin, "integ-logout-planter")
        restorer = BrowserSession(
            browser_pool,
            ContextType.AGENT,
            session_vault=session_vault,
            auto_restore_domains=["127.0.0.1"],
            allow_private_networks=True,
        )
        try:
            await restorer.new_tab(origin)
            assert await restorer.evaluate("localStorage.getItem('integ_key')") == "world"
            await restorer.evaluate("localStorage.clear()")
        finally:
            await restorer.close()

    entry = await session_vault.load("127.0.0.1")
    assert entry is not None
    assert entry.storage_state["origins"] == []


@pytest.mark.integration
@pytest.mark.slow
@pytest.mark.asyncio
async def test_close_keeps_the_stored_login_when_its_origin_was_visited_before_the_restore(
    browser_pool: GlobalBrowserPool,
    session_vault: SessionVault,
) -> None:
    """A visit that came before the restore shows the origin's storage from before it, so the close keeps the login.

    A holder session keeps the shared browser context alive after the visitor closes, so the restoring session restores
    into a context that already visited the origin, and no open page of that origin takes the stored copy.
    """
    shared_key = "integ-visit-before-restore"
    with loopback_server() as origin, loopback_server() as sibling:
        await _save_login(browser_pool, session_vault, origin, "integ-visit-planter")
        holder = BrowserSession(browser_pool, ContextType.AGENT, context_key=shared_key, allow_private_networks=True)
        try:
            await holder.new_tab("about:blank")
            visitor = BrowserSession(
                browser_pool, ContextType.AGENT, context_key=shared_key, allow_private_networks=True
            )
            try:
                await visitor.new_tab(origin)
                await visitor.evaluate("localStorage.setItem('integ_key', 'leftover')")
                await visitor.navigate(sibling)
            finally:
                await visitor.close()
            restorer = BrowserSession(
                browser_pool,
                ContextType.AGENT,
                context_key=shared_key,
                session_vault=session_vault,
                auto_restore_domains=["127.0.0.1"],
                allow_private_networks=True,
            )
            try:
                await restorer.new_tab(sibling)
            finally:
                await restorer.close()
        finally:
            await holder.close()

    entry = await session_vault.load("127.0.0.1")
    assert entry is not None
    assert entry.storage_state["origins"] == [
        {"origin": origin, "localStorage": [{"name": "integ_key", "value": "world"}]},
    ]


@pytest.mark.integration
@pytest.mark.slow
@pytest.mark.asyncio
async def test_close_keeps_a_login_made_in_a_popup_opened_straight_at_its_origin(
    browser_pool: GlobalBrowserPool,
    session_vault: SessionVault,
) -> None:
    """A login made in a popup opened straight at the bound origin is written back once the popup has closed.

    The popup commits its document before the context's page event reaches the origin log, so the log learns the origin
    from the committed URL; without that the close would keep the stored login.
    """
    with loopback_server() as origin, loopback_server() as opener:
        await _save_login(browser_pool, session_vault, origin, "integ-popup-planter")
        restorer = BrowserSession(
            browser_pool,
            ContextType.AGENT,
            session_vault=session_vault,
            auto_restore_domains=["127.0.0.1"],
            allow_private_networks=True,
        )
        try:
            await restorer.new_tab(opener)
            context = restorer.get_active_page().context
            # Local mode grants an origin the agent names before any document of it commits; a navigation that fails
            # to commit leaves exactly this state. Without the grant the request filter aborts the popup document.
            private_origin_grants(context).grant(origin)
            async with context.expect_page() as popup_info:
                await restorer.evaluate(f"window.open('{origin}/')")
            popup = await popup_info.value
            await popup.wait_for_load_state()
            await popup.evaluate("localStorage.setItem('integ_key', 'popup-login')")
            await popup.close()
        finally:
            await restorer.close()

    entry = await session_vault.load("127.0.0.1")
    assert entry is not None
    assert entry.storage_state["origins"] == [
        {"origin": origin, "localStorage": [{"name": "integ_key", "value": "popup-login"}]},
    ]
