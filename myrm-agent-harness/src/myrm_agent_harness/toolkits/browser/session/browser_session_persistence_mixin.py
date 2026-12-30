"""Encrypted session save/restore API for BrowserSession.

[INPUT]
- session_persistence::SessionPersistence (POS: encrypted save/restore/list/delete of one domain's session)

[OUTPUT]
- BrowserSessionPersistenceMixin: save_session / restore_session / list / delete when SessionVault is configured.
- require_persistence: decorator: check SessionPersistence is configured.

[POS]
Encrypted session save/restore API for BrowserSession. Records the domains the vault held during this
session and the domains deleted here (``_seen_vault_domains``): the save on close skips such a domain until
save_session saves it again. Delete also clears the live cookies of the domain.
"""

from __future__ import annotations

import functools
import logging
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING

from .session_host import SessionHost
from .session_persistence import SessionPersistence
from .storage_state import origin_of

if TYPE_CHECKING:
    from .tab_controller import TabController

logger = logging.getLogger(__name__)


def require_persistence[**P](func: Callable[P, Awaitable[str]]) -> Callable[P, Awaitable[str]]:
    @functools.wraps(func)
    async def wrapper(*args: P.args, **kwargs: P.kwargs) -> str:
        self = args[0]
        if getattr(self, "_persistence", None) is None:
            return "Error: SessionVault not configured for this BrowserSession"
        return await func(*args, **kwargs)

    return wrapper


class BrowserSessionPersistenceMixin(SessionHost):
    """save_session / restore_session / list / delete when SessionVault is configured."""

    _persistence: SessionPersistence | None
    _tab_controller: TabController
    _seen_vault_domains: set[str]

    @require_persistence
    async def save_session(self, domain: str) -> str:
        from ..session_vault.backends.file_backend import is_valid_domain_name

        if not is_valid_domain_name(domain):
            return (
                f"Error: Invalid domain name: {domain!r}. Only [a-zA-Z0-9._-:] allowed, no path traversal (.., /, \\)"
            )

        await self._ensure_components()
        page = self._tab_controller.get_active_page()
        context = page.context

        assert self._persistence is not None  # require_persistence guards this
        # The page is on the origin it saves from, so that origin's live localStorage is the session's truth.
        result = await self._persistence.save(context, domain, origin_of(page.url), origin_loaded=True)
        if not result.startswith("Error:"):
            self._seen_vault_domains.add(domain)
        return result

    @require_persistence
    async def restore_session(self, domain: str) -> str:
        from ..session_vault.backends.file_backend import is_valid_domain_name

        if not is_valid_domain_name(domain):
            return (
                f"Error: Invalid domain name: {domain!r}. Only [a-zA-Z0-9._-:] allowed, no path traversal (.., /, \\)"
            )

        await self._ensure_components()
        page = self._tab_controller.get_active_page()

        assert self._persistence is not None  # require_persistence guards this
        result = await self._persistence.restore(page.context, domain)
        await self._note_vault_session(domain)
        return result

    @require_persistence
    async def list_sessions(self) -> str:
        assert self._persistence is not None  # require_persistence guards this
        return await self._persistence.list_domains()

    @require_persistence
    async def delete_session(self, domain: str) -> str:
        from ..session_vault.backends.file_backend import is_valid_domain_name

        if not is_valid_domain_name(domain):
            return (
                f"Error: Invalid domain name: {domain!r}. Only [a-zA-Z0-9._-:] allowed, no path traversal (.., /, \\)"
            )

        assert self._persistence is not None  # require_persistence guards this
        result = await self._persistence.delete(domain)
        # The domain is marked even when it was never held: a login the user deleted is not written back on close,
        # and only an explicit save_session makes the domain saveable on close again.
        self._seen_vault_domains.add(domain)
        if await self._clear_live_cookies(domain):
            return result
        return f"{result}. Its live cookies could not be cleared, so this browser session may still be logged in there"

    async def _note_vault_session(self, domain: str) -> None:
        """Record that the vault holds *domain*. A session the vault later drops is then not written back on close."""
        assert self._persistence is not None  # callers run only when persistence is configured
        if await self._persistence.load_entry(domain) is not None:
            self._seen_vault_domains.add(domain)

    async def _clear_live_cookies(self, domain: str) -> bool:
        """Remove the cookies of *domain* from the active page's context.

        Returns False when the cookies could not be cleared: no page is open, or the browser refused a removal.
        """
        try:
            context = self._tab_controller.get_active_page().context
            for cookie in await context.cookies():
                if SessionPersistence.is_cookie_for_domain(cookie.get("domain", ""), domain):
                    # Exact name, domain and path: the filter then removes only this cookie.
                    await context.clear_cookies(name=cookie["name"], domain=cookie["domain"], path=cookie["path"])
        except Exception as exc:
            logger.warning("Failed to clear live cookies for %s: %s", domain, exc)
            return False
        return True
