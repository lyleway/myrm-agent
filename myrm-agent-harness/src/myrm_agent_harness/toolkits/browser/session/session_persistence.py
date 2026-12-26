"""Session persistence operations using encrypted SessionVault.


[INPUT]
- session_vault::SessionVault (POS: AES-256-GCM encrypted session storage)
- patchright.async_api::BrowserContext (POS: browser context)
- storage_state::normalize_cookies, build_localstorage_script (POS: cookie/localStorage normalisation)

[OUTPUT]
- SessionPersistence: encrypted session persistence helper
  - save(context, domain) -> str: save encrypted session (domain-filtered cookies); an ``Error:`` message and no write when nothing matches the domain
  - restore(context, domain) -> str: restore encrypted session (normalised cookies + origin-guarded localStorage)
  - list_domains() -> str: list all sessions
  - delete(domain) -> str: delete session
  - cleanup_expired() -> int: clean up expired sessions
  - exists(domain) -> bool: whether the vault holds a readable, unexpired session for the domain

[POS]
Encrypted session persistence. Handles save/restore/list/delete with cookie domain filtering,
normalised cookie injection (expires/sameSite), and origin-guarded localStorage (init script for later documents, immediate evaluation for open pages).
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

if TYPE_CHECKING:
    from patchright.async_api import BrowserContext

    from ..session_vault import SessionVault

logger = logging.getLogger(__name__)


class SessionPersistence:
    """Encrypted session persistence helper.

    Responsibilities:
    1. Save session state (cookies + localStorage) with AES-256-GCM encryption
    2. Restore session state with automatic expiration check
    3. List / delete saved sessions
    4. Cookie domain filtering (keep only target domain cookies)
    5. Expired session cleanup
    """

    def __init__(self, vault: SessionVault):
        """Initialize session persistence operations.

        Args:
            vault: SessionVault instance for encrypted storage.
        """
        self._vault = vault

    async def save(self, context: BrowserContext, domain: str) -> str:
        """Save session state to encrypted storage.

        Uses AES-256-GCM encryption with a default 30-day TTL.
        Auto-filters cookies to keep only those matching the target domain
        (including subdomain matching).

        Args:
            context: Browser context to extract state from.
            domain: Target domain for cookie filtering.

        Returns:
            Operation result description; an ``Error:`` message, with the vault untouched, when no cookie and no
            localStorage item belongs to ``domain`` (saving would only replace a working session with an empty one).
        """
        import time

        start_time = time.time()

        try:
            storage_state = await context.storage_state()
        except Exception as exc:
            logger.error("Failed to get storage state for %s: %s", domain, exc)
            return "Error: Failed to retrieve browser storage state"

        total_cookies = len(storage_state.get("cookies", []))
        filtered_cookies = [
            cookie
            for cookie in storage_state.get("cookies", [])
            if self.is_cookie_for_domain(cookie.get("domain", ""), domain)
        ]
        storage_state["cookies"] = filtered_cookies

        # localStorage is matched by origin host with the cookie rule, so another origin's entries cannot make
        # an empty save look like a session and overwrite the stored login.
        local_storage_count = sum(
            len(origin.get("localStorage", []))
            for origin in storage_state.get("origins", [])
            if self.is_cookie_for_domain(urlsplit(origin.get("origin", "")).hostname or "", domain)
        )

        if not filtered_cookies and local_storage_count == 0:
            logger.warning(
                "SessionPersistence: nothing to save for %s (%d cookies in the browser, none match the domain)",
                domain,
                total_cookies,
            )
            return (
                f"Error: No cookies or localStorage items matched {domain!r}; nothing was saved. Cookies are matched "
                "by hostname: retry with the exact hostname of the page you logged in on "
                "(for example 'www.example.com') after the login has finished."
            )

        try:
            await self._vault.save(
                domain=domain,
                storage_state=storage_state,
            )
        except Exception as exc:
            logger.error("Failed to save session for %s: %s", domain, exc)
            return "Error: Failed to save session"

        elapsed_ms = (time.time() - start_time) * 1000
        logger.info(
            "SessionPersistence: saved session for %s - "
            "%d/%d cookies (filtered), %d localStorage items, elapsed=%.1fms",
            domain,
            len(filtered_cookies),
            total_cookies,
            local_storage_count,
            elapsed_ms,
        )

        return (
            f"Saved encrypted session for {domain} "
            f"({len(filtered_cookies)} cookies, {local_storage_count} localStorage items)"
        )

    async def restore(self, context: BrowserContext, domain: str) -> str:
        """Restore session state from encrypted storage.

        Auto-filters expired sessions (default 30-day TTL).
        Cookies are normalised (expires/sameSite) before injection.
        localStorage is an init script for later documents of its origin and is written at once to open pages.

        Args:
            context: Browser context to inject state into.
            domain: Target domain.

        Returns:
            Operation result description.
        """
        import time

        start_time = time.time()

        try:
            entry = await self._vault.load(domain)
        except Exception as exc:
            logger.error("Failed to load session for %s: %s", domain, exc)
            return "Error: Failed to load session"

        if entry is None:
            return f"No saved session found for domain: {domain} (or session expired)"

        from .storage_state import build_localstorage_script, normalize_cookies

        cookies = normalize_cookies(entry.storage_state.get("cookies", []))
        try:
            await context.add_cookies(cookies)  # type: ignore[arg-type]  # patchright does not export SetCookieParam
        except Exception as exc:
            logger.error("Failed to inject cookies for %s: %s", domain, exc)
            return "Error: Failed to inject cookies"

        local_storage_count = 0
        local_storage_origins = entry.storage_state.get("origins", [])
        for origin_data in local_storage_origins:
            origin = origin_data.get("origin")
            local_storage = origin_data.get("localStorage", [])
            if local_storage and origin:
                try:
                    js_code = build_localstorage_script(local_storage, origin)
                    await context.add_init_script(js_code)
                    # Also immediately execute on existing pages in context matching origin
                    for page in context.pages:
                        try:
                            page_url = page.url
                            if page_url and page_url != "about:blank":
                                from urllib.parse import urlparse

                                parsed = urlparse(page_url)
                                page_origin = f"{parsed.scheme}://{parsed.netloc}"
                                if page_origin == origin:
                                    await page.evaluate(js_code)
                        except Exception:
                            pass
                    local_storage_count += len(local_storage)
                except Exception as exc:
                    logger.warning(
                        "Failed to inject localStorage for %s (origin %s): %s",
                        domain,
                        origin,
                        exc,
                    )

        elapsed_ms = (time.time() - start_time) * 1000
        logger.info(
            "SessionPersistence: restored session for %s - %d cookies, %d localStorage items, elapsed=%.1fms",
            domain,
            len(cookies),
            local_storage_count,
            elapsed_ms,
        )

        return f"Restored encrypted session for {domain} ({len(cookies)} cookies, {local_storage_count} localStorage items)"

    async def list_domains(self) -> str:
        """List all saved session domains.

        Returns:
            Formatted session list description.
        """
        domains = await self._vault.list_domains()

        if not domains:
            return "No saved sessions"

        return "Saved sessions:\n" + "\n".join(f"- {d}" for d in domains)

    async def delete(self, domain: str) -> str:
        """Delete a saved session.

        Args:
            domain: Target domain.

        Returns:
            Operation result description.
        """
        deleted = await self._vault.delete(domain)

        if deleted:
            logger.info("SessionPersistence: deleted encrypted session for %s", domain)
            return f"Deleted encrypted session for {domain}"
        else:
            return f"No saved session found for domain: {domain}"

    async def cleanup_expired(self) -> int:
        """Remove all expired sessions.

        Returns:
            Number of sessions removed.
        """
        try:
            removed = await self._vault.cleanup_expired()
            if removed > 0:
                logger.info("SessionPersistence: cleaned up %d expired session(s)", removed)
            return removed
        except Exception as exc:
            logger.warning("SessionPersistence: failed to cleanup expired sessions: %s", exc)
            return 0

    async def exists(self, domain: str) -> bool:
        """Whether the vault holds a readable, unexpired session for *domain*.

        Reads through ``load``, which removes an expired file as it reads it: a file that has expired is absent, not
        merely present on disk. A file that cannot be read is reported absent as well.
        """
        try:
            return await self._vault.load(domain) is not None
        except Exception as exc:
            logger.warning("SessionPersistence: cannot read the session for %s: %s", domain, exc)
            return False

    @staticmethod
    def is_cookie_for_domain(cookie_domain: str, target_domain: str) -> bool:
        """Check if a cookie belongs to the target domain.

        Supports subdomain matching via leading dot:
        - .github.com matches github.com and api.github.com
        - github.com matches only github.com

        The target may include a port (e.g. ``127.0.0.1:8080``) — the port is
        stripped before matching because cookie domains never carry a port.

        Args:
            cookie_domain: Cookie's domain field.
            target_domain: Target domain to match against.

        Returns:
            True if the cookie belongs to the target domain.
        """
        cookie_domain = cookie_domain.lower().strip()
        target_domain = target_domain.lower().strip()

        # Cookie domains have no port. Strip an IPv4 ``host:port`` suffix;
        # for bracketed IPv6 (``[::1]:8080``) the port sits after the closing
        # bracket, which ``rsplit`` on the last colon handles the same way.
        if ":" in target_domain:
            target_domain = target_domain.rsplit(":", 1)[0]

        if cookie_domain.startswith("."):
            base_domain = cookie_domain[1:]
            return target_domain == base_domain or target_domain.endswith("." + base_domain)
        return cookie_domain == target_domain
