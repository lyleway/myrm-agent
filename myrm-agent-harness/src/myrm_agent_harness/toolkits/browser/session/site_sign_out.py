"""Signing the browsers out of one website: its cookies and storage in the live contexts, and its saved sessions.

[INPUT]
- patchright.async_api::BrowserContext (POS: the live context whose cookies and storage are cleared)
- session.session_persistence::SessionPersistence (POS: the rule that decides which cookies a host is sent)
- session.storage_state::origin_of (POS: the origin of an open tab)
- session_vault::CorruptedSessionError, SessionEntry, SessionVault (POS: the saved sessions the sign-out removes)

[OUTPUT]
- sign_out_of_contexts: clears a website's cookies and origin storage in each context
- delete_saved_sessions_of: deletes the saved sessions that hold a login of a website, and returns their domains
- SignOutBlockedError: a context cannot clear its storage because its browser has no DevTools protocol (Firefox)

[POS]
Used when a credential bound to a website is deleted or bound elsewhere: the login its agents left behind must not
outlive the binding. Cookies go by the rule a browser sends them by, so a cookie of a parent domain goes too; storage
goes by origin, and the sessionStorage of the open tabs of that origin is cleared. A context that cannot clear its
storage raises SignOutBlockedError, so the caller keeps the credential and can retry once that browser is closed.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from myrm_agent_harness.toolkits.browser.session.session_persistence import SessionPersistence
from myrm_agent_harness.toolkits.browser.session.storage_state import origin_of
from myrm_agent_harness.toolkits.browser.session_vault import CorruptedSessionError

if TYPE_CHECKING:
    from patchright.async_api import BrowserContext, CDPSession, Page

    from myrm_agent_harness.toolkits.browser.session_vault import SessionEntry, SessionVault

# What a website keeps under its origin. Cookies are cleared by domain instead: a browser sends a cookie by the domain
# it was set for, which is not the origin.
_ORIGIN_STORAGE_TYPES = "local_storage,indexeddb,cache_storage,service_workers"


class SignOutBlockedError(RuntimeError):
    """A browser that is still open cannot clear a website's storage, so the sign-out is not complete."""


async def sign_out_of_contexts(contexts: Iterable[BrowserContext], origin: str) -> None:
    """Clear the cookies and origin storage of *origin* in every context, and its sessionStorage in the open tabs.

    Raises:
        SignOutBlockedError: A context cannot clear its storage. The contexts before it stay cleared, and a retry clears
            the rest.
    """
    host = urlsplit(origin).hostname or ""
    for context in contexts:
        await _clear_cookies(context, host)
        await _clear_origin_storage(context, origin)


async def delete_saved_sessions_of(vault: SessionVault, origin: str) -> list[str]:
    """Delete the saved sessions of *vault* that hold a login of *origin*, and return their domains.

    A session holds the login when it was saved on that origin, or when one of its cookies is sent to the origin's host.
    The whole session goes, since a session is stored per domain and the next save_session writes the domain again. The
    deletion leaves a record, so a live session of that domain does not write the login back when it closes.
    """
    host = urlsplit(origin).hostname or ""
    removed: list[str] = []
    for domain in await vault.list_domains():
        try:
            entry = await vault.load(domain)
        except CorruptedSessionError:
            continue  # the vault has set the file aside, so no usable login is left in it
        if entry is not None and _holds_login_of(entry, origin, host):
            await vault.delete(domain)
            removed.append(domain)
    return removed


async def _clear_cookies(context: BrowserContext, host: str) -> None:
    for cookie in await context.cookies():
        if SessionPersistence.is_cookie_for_domain(cookie["domain"], host):
            await context.clear_cookies(name=cookie["name"], domain=cookie["domain"], path=cookie["path"])


async def _clear_origin_storage(context: BrowserContext, origin: str) -> None:
    # CDP's storage domain is the one that clears an origin's storage, and a CDP session is opened on a page.
    temporary = not context.pages
    page = await context.new_page() if temporary else context.pages[0]
    try:
        cdp = await _open_devtools_session(context, page, origin)
        try:
            await cdp.send("Storage.clearDataForOrigin", {"origin": origin, "storageTypes": _ORIGIN_STORAGE_TYPES})
        finally:
            await cdp.detach()
        # sessionStorage belongs to a tab, which the storage domain does not reach.
        for tab in context.pages:
            if origin_of(tab.url) == origin:
                await tab.evaluate("sessionStorage.clear()")
    finally:
        if temporary:
            await page.close()


async def _open_devtools_session(context: BrowserContext, page: Page, origin: str) -> CDPSession:
    try:
        return await context.new_cdp_session(page)
    except Exception as exc:
        # Only Chromium speaks the DevTools protocol; a Firefox-based context refuses the session here.
        raise SignOutBlockedError(
            f"Cannot sign out of {origin}: a browser that is still open cannot clear its storage. "
            "Close it, then try again."
        ) from exc


def _holds_login_of(entry: SessionEntry, origin: str, host: str) -> bool:
    if entry.origin == origin:
        return True
    cookies = entry.storage_state.get("cookies", [])
    return any(SessionPersistence.is_cookie_for_domain(cookie["domain"], host) for cookie in cookies)
