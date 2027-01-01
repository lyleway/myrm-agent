"""Session persistence operations using encrypted SessionVault.


[INPUT]
- session_vault::SessionVault, SessionEntry (POS: AES-256-GCM encrypted session storage)
- patchright.async_api::BrowserContext (POS: browser context)
- storage_state::normalize_cookies, build_localstorage_script, origin_of (POS: cookie/localStorage normalisation, origin of a URL)
- origin_visits::origin_visit_log (POS: which origins the context has loaded since the stored copy reached it)

[OUTPUT]
- SessionPersistence: encrypted session persistence helper
  - save(context, domain, origin, *, origin_loaded, unless_deleted=False) -> str: save the domain's cookies and the localStorage of ``origin``, the page the login was made on; the live localStorage when ``origin_loaded``, else the stored copy; with ``unless_deleted`` (a write-back) a domain deleted since is not written again; an ``Error:`` message, with the vault untouched, when the origin is missing or not part of the domain, when nothing matches, or when the domain is deleted
  - restore(context, domain) -> str: restore the cookies (matched by hostname) and the localStorage bound to the saved origin
  - load_entry(domain) -> SessionEntry | None: the readable, unexpired session of the domain, or None
  - list_domains() -> str: list all sessions
  - delete(domain) -> str: delete the session and leave a deletion record
  - cleanup_expired() -> int: clean up expired sessions
- install_local_storage(context, origin, items) -> int: deliver stored localStorage items of one origin into a context

[POS]
Encrypted session persistence. Cookies are matched by hostname. localStorage is bound to the one origin the session was saved from:
another site's storage never enters the session, and a session without a binding restores its cookies only. The live localStorage
of the bound origin is written back only once a document of that origin has loaded; until then the stored copy stands.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from .origin_visits import origin_visit_log
from .storage_state import build_localstorage_script, normalize_cookies, origin_of

if TYPE_CHECKING:
    from patchright.async_api import BrowserContext

    from ..session_vault import SessionEntry, SessionVault

logger = logging.getLogger(__name__)

_UNBOUND_NOTE = (
    ". Its localStorage was not restored: the session is not bound to an origin; save it again from its site"
)


class SessionPersistence:
    """Encrypted session persistence helper.

    Responsibilities:
    1. Save session state (cookies + the localStorage of one origin) with AES-256-GCM encryption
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

    async def save(
        self,
        context: BrowserContext,
        domain: str,
        origin: str | None,
        *,
        origin_loaded: bool,
        unless_deleted: bool = False,
    ) -> str:
        """Save the session of *domain*, bound to *origin*.

        Cookies are the domain's, matched by hostname. localStorage is the entries of *origin* only, so another site's
        storage never becomes part of this session. When *origin_loaded* is False the context's storage for *origin* is
        not yet the session's truth, so the stored entries of *origin* are kept rather than overwritten with what the
        context holds. The vault is written only when *origin* is a host of *domain* and something matches; a rejected
        save leaves the stored session as it was.

        Args:
            context: Browser context to extract state from.
            domain: Target domain for cookie filtering.
            origin: Web origin the session is bound to, or None when the page has no web origin.
            origin_loaded: Whether a document of *origin* has loaded in *context* since the stored copy was installed.
                The caller passes True when its page is on *origin*.
            unless_deleted: A write-back of a live session: a domain deleted since is not written again until an
                explicit save re-adds it.

        Returns:
            Operation result description; an ``Error:`` message when nothing was saved.
        """
        if origin is None:
            return (
                f"Error: The page has no web address to bind the session of {domain!r} to; "
                f"open a page of {domain!r} and retry. Nothing was saved."
            )
        if not self.is_origin_for_domain(origin, domain):
            return (
                f"Error: The page is on {origin}, which is not part of {domain!r}; nothing was saved. "
                f"Save from a page of {domain!r}."
            )

        start_time = time.time()

        try:
            storage_state = await context.storage_state()
        except Exception as exc:
            logger.error("Failed to get storage state for %s: %s", domain, exc)
            return "Error: Failed to retrieve browser storage state"

        cookies = [
            cookie
            for cookie in storage_state.get("cookies", [])
            if self.is_cookie_for_domain(cookie.get("domain", ""), domain)
        ]
        origins: list[Mapping[str, object]] = (
            [entry for entry in storage_state.get("origins", []) if entry.get("origin") == origin]
            if origin_loaded
            else await self._stored_origin_entries(domain, origin)
        )
        local_storage_count = _count_local_storage(origins)

        if not cookies and local_storage_count == 0:
            logger.warning(
                "SessionPersistence: nothing to save for %s from %s (%d cookies in the browser, none match)",
                domain,
                origin,
                len(storage_state.get("cookies", [])),
            )
            return (
                f"Error: No cookies or localStorage items of {origin} matched {domain!r}; nothing was saved. "
                "Cookies are matched by hostname: retry with the exact hostname of the page you logged in on "
                "(for example 'www.example.com') after the login has finished."
            )

        try:
            written = await self._vault.save(
                domain=domain,
                storage_state={"cookies": cookies, "origins": origins},
                origin=origin,
                unless_deleted=unless_deleted,
            )
        except Exception as exc:
            logger.error("Failed to save session for %s: %s", domain, exc)
            return "Error: Failed to save session"
        if not written:
            return (
                f"Error: {domain!r} was deleted, so its live login was not written back; "
                "save_session saves the domain again"
            )

        elapsed_ms = (time.time() - start_time) * 1000
        logger.info(
            "SessionPersistence: saved session for %s from %s - %d cookies, %d localStorage items, elapsed=%.1fms",
            domain,
            origin,
            len(cookies),
            local_storage_count,
            elapsed_ms,
        )

        return (
            f"Saved encrypted session for {domain} from {origin} "
            f"({len(cookies)} cookies, {local_storage_count} localStorage items)"
        )

    async def restore(self, context: BrowserContext, domain: str) -> str:
        """Restore session state from encrypted storage.

        Auto-filters expired sessions (default 30-day TTL).
        Cookies are normalised (expires/sameSite) before injection.
        localStorage is restored for the origin the session is bound to only.

        Args:
            context: Browser context to inject state into.
            domain: Target domain.

        Returns:
            Operation result description.
        """
        start_time = time.time()

        try:
            entry = await self._vault.load(domain)
        except Exception as exc:
            logger.error("Failed to load session for %s: %s", domain, exc)
            return "Error: Failed to load session"

        if entry is None:
            return f"No saved session found for domain: {domain} (or session expired)"

        cookies = normalize_cookies(entry.storage_state.get("cookies", []))
        try:
            await context.add_cookies(cookies)  # type: ignore[arg-type]  # patchright does not export SetCookieParam
        except Exception as exc:
            logger.error("Failed to inject cookies for %s: %s", domain, exc)
            return "Error: Failed to inject cookies"

        local_storage_count = await self._restore_local_storage(context, entry)

        elapsed_ms = (time.time() - start_time) * 1000
        logger.info(
            "SessionPersistence: restored session for %s - %d cookies, %d localStorage items, elapsed=%.1fms",
            domain,
            len(cookies),
            local_storage_count,
            elapsed_ms,
        )

        return (
            f"Restored encrypted session for {domain} ({len(cookies)} cookies, {local_storage_count} localStorage items)"
            f"{_unbound_note(entry)}"
        )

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

    async def load_entry(self, domain: str) -> SessionEntry | None:
        """The readable, unexpired session of *domain*; None when it is absent, expired or unreadable.

        Reads through ``load``, which removes an expired file as it reads it: a file that has expired is absent, not
        merely present on disk.
        """
        try:
            return await self._vault.load(domain)
        except Exception as exc:
            logger.warning("SessionPersistence: cannot read the session for %s: %s", domain, exc)
            return None

    async def _stored_origin_entries(self, domain: str, origin: str) -> list[Mapping[str, object]]:
        """The stored localStorage entries of *origin*: the saved session's when it is bound to *origin*, else none."""
        entry = await self.load_entry(domain)
        if entry is None or entry.origin != origin:
            return []
        return [bucket for bucket in entry.storage_state.get("origins", []) if bucket.get("origin") == origin]

    @staticmethod
    async def _restore_local_storage(context: BrowserContext, entry: SessionEntry) -> int:
        """Install the localStorage bound to the session's origin and return the number of items installed."""
        origin = entry.origin
        if origin is None:
            return 0
        items: list[Mapping[str, object]] = next(
            (
                bucket.get("localStorage", [])
                for bucket in entry.storage_state.get("origins", [])
                if bucket.get("origin") == origin
            ),
            [],
        )
        return await install_local_storage(context, origin, items)

    @staticmethod
    def is_origin_for_domain(origin: str, domain: str) -> bool:
        """Whether the host of *origin* is *domain* or one of its subdomains.

        Both sides are read by ``urlsplit`` so a bracketed IPv6 host compares equal to its origin form, and a port on
        *domain* is ignored. A malformed value is never a match.
        """
        try:
            host = urlsplit(origin).hostname or ""
            base = urlsplit(f"//{domain.strip()}").hostname or ""
        except ValueError:
            return False
        return bool(base) and (host == base or host.endswith("." + base))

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


async def install_local_storage(context: BrowserContext, origin: str, items: Sequence[Mapping[str, object]]) -> int:
    """Install the localStorage *items* of *origin* into *context* and return the number of items installed.

    An init script covers every document of the origin that loads later. A document that has already loaded does not
    run init scripts, so the script also runs in each open document of the origin. The origin log then counts the origin
    as loaded from those documents on: a document loaded before the install shows storage from before it.
    """
    if not items:
        return 0
    script = build_localstorage_script(items, origin)
    try:
        await context.add_init_script(script)
    except Exception as exc:
        logger.warning("Failed to inject localStorage for origin %s: %s", origin, exc)
        return 0
    log = origin_visit_log(context)
    log.forget(origin)
    for page in context.pages:
        if origin_of(page.url) == origin:
            try:
                await page.evaluate(script)
            except Exception as exc:  # the page navigated away or closed meanwhile: the copy did not reach it
                logger.warning("localStorage evaluate failed for %s: %s", origin, exc)
            else:
                log.note(origin)
    return len(items)


def _count_local_storage(origins: Sequence[Mapping[str, object]]) -> int:
    """The number of localStorage items across the origin entries of a storage state."""
    total = 0
    for origin in origins:
        items = origin.get("localStorage")
        if isinstance(items, list):
            total += len(items)
    return total


def _unbound_note(entry: SessionEntry) -> str:
    """The restore result's note when a session without an origin holds localStorage that cannot be restored."""
    if entry.origin is None and any(bucket.get("localStorage") for bucket in entry.storage_state.get("origins", [])):
        return _UNBOUND_NOTE
    return ""
