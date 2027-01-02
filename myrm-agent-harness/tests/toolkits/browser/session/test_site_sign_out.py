"""Signing out of a website clears its cookies and origin storage in each live context and removes the saved sessions that
hold its login. A cookie goes by the domain a browser sends it by; a context that cannot clear its storage raises
SignOutBlockedError, so the caller keeps the credential."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, call

import pytest

from myrm_agent_harness.core.security.credential_binding import SignOutBlockedError
from myrm_agent_harness.toolkits.browser.session.site_sign_out import (
    delete_saved_sessions_of,
    sign_out_of_contexts,
)
from myrm_agent_harness.toolkits.browser.session_vault import CorruptedSessionError, SessionEntry, SessionVault

ORIGIN = "https://bank.example"
STORAGE_TYPES = "local_storage,indexeddb,cache_storage,service_workers"


def _cookie(name: str, domain: str, path: str = "/") -> dict[str, str]:
    return {"name": name, "domain": domain, "path": path}


def _state(cookie: dict[str, str]) -> dict[str, list[dict[str, str]]]:
    """A saved session holding one cookie, in the Playwright storage-state shape."""
    return {"cookies": [cookie], "origins": []}


def _tab(url: str) -> AsyncMock:
    tab = AsyncMock()
    tab.url = url
    return tab


def _context(*, cookies: list[dict[str, str]] | None = None, tabs: list[AsyncMock] | None = None) -> MagicMock:
    context = MagicMock()
    context.cookies = AsyncMock(return_value=cookies or [])
    context.clear_cookies = AsyncMock()
    context.pages = tabs or []
    context.new_page = AsyncMock(return_value=_tab("about:blank"))
    context.new_cdp_session = AsyncMock(return_value=AsyncMock())
    return context


class TestSignOutOfContexts:
    async def test_the_cookies_the_browser_sends_to_the_site_are_cleared_and_no_others(self) -> None:
        context = _context(
            cookies=[
                _cookie("sid", "bank.example"),  # host-only on the site
                _cookie("token", ".bank.example"),  # domain cookie, sent to the site and its subdomains
                _cookie("app", "app.bank.example"),  # host-only on a subdomain: not sent to the site
                _cookie("trap", ".notbank.example"),  # a suffix of the host but no parent domain
                _cookie("other", "shop.example"),
            ],
            tabs=[_tab("https://bank.example/")],
        )

        await sign_out_of_contexts([context], ORIGIN)

        assert context.clear_cookies.await_args_list == [
            call(name="sid", domain="bank.example", path="/"),
            call(name="token", domain=".bank.example", path="/"),
        ]

    async def test_the_origin_storage_is_cleared_over_cdp_in_each_context(self) -> None:
        first, second = _context(), _context()

        await sign_out_of_contexts([first, second], ORIGIN)

        for context in (first, second):
            cdp = context.new_cdp_session.return_value
            cdp.send.assert_awaited_once_with(
                "Storage.clearDataForOrigin", {"origin": ORIGIN, "storageTypes": STORAGE_TYPES}
            )
            cdp.detach.assert_awaited_once()

    async def test_a_context_with_no_open_page_is_cleared_through_a_temporary_page_that_is_closed(self) -> None:
        context = _context()

        await sign_out_of_contexts([context], ORIGIN)

        temporary = context.new_page.return_value
        context.new_cdp_session.assert_awaited_once_with(temporary)
        temporary.close.assert_awaited_once()

    async def test_the_temporary_page_is_closed_even_when_the_clearing_fails(self) -> None:
        context = _context()
        context.new_cdp_session.side_effect = RuntimeError("no CDP session")

        with pytest.raises(SignOutBlockedError, match="still open"):
            await sign_out_of_contexts([context], ORIGIN)

        context.new_page.return_value.close.assert_awaited_once()

    async def test_the_session_storage_of_the_open_tabs_on_the_site_is_cleared_and_no_other(self) -> None:
        bank, shop = _tab("https://bank.example/account"), _tab("https://shop.example/")
        context = _context(tabs=[bank, shop])

        await sign_out_of_contexts([context], ORIGIN)

        bank.evaluate.assert_awaited_once_with("sessionStorage.clear()")
        shop.evaluate.assert_not_awaited()

    async def test_a_context_that_cannot_clear_its_storage_raises_and_the_cookies_cleared_stay_cleared(self) -> None:
        first = _context(cookies=[_cookie("sid", "bank.example")])
        second = _context(cookies=[_cookie("sid", "bank.example")])
        second.new_cdp_session.side_effect = RuntimeError("no CDP session")

        with pytest.raises(SignOutBlockedError, match="Close it, then try again"):
            await sign_out_of_contexts([first, second], ORIGIN)

        first.clear_cookies.assert_awaited_once()
        second.clear_cookies.assert_awaited_once()


class TestDeleteSavedSessions:
    async def test_the_sessions_that_hold_the_login_are_deleted_and_the_others_kept(
        self, session_vault: SessionVault
    ) -> None:
        await session_vault.save("bank.example", _state(_cookie("sid", "bank.example")), origin=ORIGIN)
        await session_vault.save("wiki.example", _state(_cookie("token", ".bank.example")))
        await session_vault.save("app.bank.example", _state(_cookie("app", "app.bank.example")))
        await session_vault.save("shop.example", _state(_cookie("cart", "shop.example")))

        removed = await delete_saved_sessions_of(session_vault, ORIGIN)

        assert sorted(removed) == ["bank.example", "wiki.example"]
        assert sorted(await session_vault.list_domains()) == ["app.bank.example", "shop.example"]

    async def test_a_deleted_session_refuses_the_write_back_of_a_live_session(
        self, session_vault: SessionVault
    ) -> None:
        await session_vault.save("bank.example", _state(_cookie("sid", "bank.example")), origin=ORIGIN)
        await delete_saved_sessions_of(session_vault, ORIGIN)

        written_back = await session_vault.save(
            "bank.example", _state(_cookie("sid", "bank.example")), unless_deleted=True
        )

        assert written_back is False

    async def test_a_corrupted_session_is_skipped_and_the_others_are_still_signed_out(
        self, session_vault: SessionVault, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        await session_vault.save("shop.example", _state(_cookie("cart", "shop.example")))
        await session_vault.save("bank.example", _state(_cookie("sid", "bank.example")), origin=ORIGIN)
        load = session_vault.load

        async def load_or_corrupted(domain: str) -> SessionEntry | None:
            if domain == "shop.example":
                raise CorruptedSessionError("Session data for shop.example is corrupted")
            return await load(domain)

        monkeypatch.setattr(session_vault, "load", load_or_corrupted)

        assert await delete_saved_sessions_of(session_vault, ORIGIN) == ["bank.example"]
