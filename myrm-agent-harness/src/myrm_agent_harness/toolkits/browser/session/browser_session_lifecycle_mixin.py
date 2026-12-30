"""BrowserSession restart/close and component initialization lifecycle.

[INPUT]
- navigation::Navigator, snapshot_manager, interactor, extractor (POS: per-tab components)
- session_persistence::SessionPersistence (POS: auto-save on close)
- ..pool.camoufox_availability::require_camoufox_ready (POS: non-downloading Camoufox readiness gate)
- ..exceptions::EngineUnavailableError (POS: engine switch refused before any state change)

[OUTPUT]
- BrowserSessionLifecycleMixin: restart (pre-flighted engine switch with rollback), close, _initialize_components, _require_* helpers

[POS]
Session lifecycle and lazy component wiring for BrowserSession. Navigation mixin
depends on _initialize_components defined here; keep Lifecycle after Navigation in MRO.
An engine switch is transactional: refused up front when it cannot apply, and rolled
back onto the previous engine when the new one fails to launch.
"""

from __future__ import annotations

import contextlib
import logging
from pathlib import Path

from myrm_agent_harness.toolkits.browser.recording_manager import RecordingManager

from ..navigation import Navigator
from .extractor import Extractor
from .interactor import Interactor
from .origin_visits import origin_visit_log
from .session_host import SessionHost
from .session_persistence import SessionPersistence, install_local_storage
from .snapshot_manager import SnapshotManager
from .storage_state import normalize_cookies, origin_of

logger = logging.getLogger(__name__)


class BrowserSessionLifecycleMixin(SessionHost):
    async def restart(self, engine: str | None = None, restore_url: bool = True) -> str:
        """Restart the browser session, optionally switching the underlying browser engine.

        Args:
            engine: Optional engine name to switch to. If None, restarts with the current engine.
            restore_url: Whether to automatically navigate to the last active URL after restart.

        Returns:
            Status message indicating successful restart.

        Raises:
            EngineUnavailableError: Switching to Camoufox was refused up front (engine not
                installed, or an attached real browser is active); the session is untouched.
            BrowserLaunchError: The switch failed after teardown. The session is rolled back
                onto its previous engine with cookies/localStorage migrated (the page is not
                reloaded), then the original error is re-raised.
        """
        from myrm_agent_harness.toolkits.browser.exceptions import EngineUnavailableError
        from myrm_agent_harness.toolkits.browser.pool.camoufox_availability import require_camoufox_ready
        from myrm_agent_harness.toolkits.browser.pool.config import BrowserEngine

        target_engine: BrowserEngine | None = None
        if engine:
            try:
                target_engine = BrowserEngine(engine)
            except ValueError:
                logger.warning(f"Invalid engine '{engine}', keeping current engine preference.")

        # Pre-flight before anything is closed: a refused switch must leave the session untouched.
        if target_engine == BrowserEngine.FIREFOX_CAMOUFOX:
            if not self.is_browser_managed():
                raise EngineUnavailableError("engine switch does not apply to an attached real browser")
            require_camoufox_ready()

        previous_preference = self._engine_preference

        # Save current state before closing
        current_url = None
        current_storage_state = None
        if self._tab_controller.list_tabs():
            with contextlib.suppress(Exception):
                page = self._tab_controller.get_active_page()
                current_url = page.url
                current_storage_state = await page.context.storage_state()

        # close() releases the tabs and observers and destroys the context unless another
        # session still holds pages in it; the restarted session keeps its context identity.
        context_key = self._context_key
        await self.close()
        self._context_key = context_key

        # Also clean up the browser instance if it has no more contexts
        try:
            browsers_to_remove = []
            for browser_inst in self._browser_pool._browsers:
                if not browser_inst.contexts:
                    logger.info(f"Browser instance {browser_inst.engine} has no more contexts, closing it.")
                    # Ensure we actually close the browser process
                    if browser_inst.browser:
                        browser_inst.expected_close = True
                        try:
                            await browser_inst.browser.close()
                        except Exception as e:
                            logger.warning(f"Error closing browser process: {e}")
                    browsers_to_remove.append(browser_inst)

            for b in browsers_to_remove:
                if b in self._browser_pool._browsers:
                    self._browser_pool._browsers.remove(b)
        except Exception as e:
            logger.warning(f"Failed to close empty browser instance during restart: {e}")

        # Update session's engine preference
        if target_engine is not None:
            self._engine_preference = target_engine
            logger.info(f"Session engine preference updated to {self._engine_preference}")

        # Re-initialize the session by requesting a new page from the pool
        # This will trigger the pool to use the updated config and engine
        # We use new_tab to bootstrap the first page
        switch_error: Exception | None = None
        try:
            await self.new_tab()
        except Exception as exc:
            if self._engine_preference == previous_preference:
                raise
            # The old browser is already gone: reopen on the previous engine so the
            # session stays usable, migrate state as usual, then surface the failure.
            logger.warning(
                f"Engine switch to {self._engine_preference} failed ({exc}); restoring {previous_preference}"
            )
            self._engine_preference = previous_preference
            switch_error = exc
            await self.new_tab()

        # Migrate storage state to the new context
        if current_storage_state:
            try:
                new_page = self._tab_controller.get_active_page()

                cookies = normalize_cookies(current_storage_state.get("cookies", []))
                if cookies:
                    await new_page.context.add_cookies(cookies)  # type: ignore[arg-type]  # patchright does not export SetCookieParam
                    logger.info(f"Successfully migrated {len(cookies)} cookies to new engine.")

                injected_count = 0
                for origin_data in current_storage_state.get("origins", []):
                    origin = origin_data.get("origin")
                    local_storage = origin_data.get("localStorage", [])
                    if origin and local_storage:
                        injected_count += await install_local_storage(new_page.context, origin, local_storage)
                if injected_count:
                    logger.info(f"Successfully migrated {injected_count} localStorage items to new engine.")
            except Exception as exc:
                # Best effort: the session stays usable on the new engine without the part of its state that failed
                logger.warning("Failed to migrate session state to the new engine: %s", exc)

        if switch_error is not None:
            raise switch_error

        # Restore state if possible
        if restore_url and current_url and current_url != "about:blank":
            try:
                await self.navigate(current_url)
                return f"Successfully restarted browser session with engine '{engine or 'default'}' and restored URL."
            except Exception:
                return "Restarted browser session, but failed to restore URL"

        return f"Successfully restarted browser session with engine '{engine or 'default'}'."

    async def close(self) -> None:
        """Close the session (releases all resources)."""
        if self._persistence is not None:
            await self._persistence.cleanup_expired()

        if self._recording_manager is not None:
            if self._recording_manager.trace_active:
                logger.warning("Trace recording was still active during session close, cleaning up state")
            if self._recording_manager.har_active:
                logger.warning("HAR recording was still active during session close, cleaning up state")

        reported_video, discarded_videos = await self._recording_files()

        if self._download_manager is not None:
            await self._download_manager.cleanup()

        self._network_logger.detach_current()
        self._console_logger.detach_current()
        await self._network_intelligence.detach()
        await self._device_emulator.detach()

        if self._auto_restore_domains and self._persistence:
            await self._auto_save_sessions_before_close()

        await self._tab_controller.close_all()

        # Destroy the BrowserContext to prevent memory leaks. Tabs are released above, so only
        # pages of other sessions sharing this key can still be in use: the last session out
        # destroys the context, an earlier one leaves it (and their tabs and cookies) alone.
        if self._context_key:
            try:
                await self._browser_pool.destroy_context(self._context_key, only_if_idle=True)
                self._context_key = None
            except Exception as e:
                logger.warning(f"Failed to destroy context during session close: {e}")

        if self._observability:
            self._observability.cleanup_recording(reported_video, discarded_videos)

        logger.info("BrowserSession: closed session")

    async def _recording_files(self) -> tuple[Path | None, list[Path]]:
        """The video of the reported page, and the videos of the session's other pages, which are not reported.

        Resolved before the tabs close. A closed page names its file just the same, so the reported page's video is
        read even when that page closed before the session ended.
        """
        if self._observability is None or not self._observability.recording_enabled:
            return None, []
        reported_page = self._tab_controller.reported_page()
        reported: Path | None = None
        discarded: list[Path] = []
        for page in self._tab_controller.recording_pages():
            video = page.video
            if video is None:
                continue
            try:
                path = Path(await video.path())
            except Exception as exc:
                logger.warning("Failed to get video path: %s", exc)
                continue
            if page is reported_page:
                reported = path
            else:
                discarded.append(path)
        return reported, discarded

    async def _auto_save_sessions_before_close(self) -> None:
        """Save the live login of each auto_restore domain before the context is released.

        A session is written back under the origin the vault bound it to; a domain the vault has never held is
        bound to the origin of the active page. That origin's localStorage is taken live only once a document of it has
        loaded in this context since the stored copy reached it; before that the stored copy stands, so an origin this
        session never opened keeps its saved login. A domain the vault no longer holds is not written back when it was
        deleted (its deletion record stands in any session) or when this session saw it expire: its live cookies are
        stale until save_session saves it again.
        """
        persistence = self._persistence
        if persistence is None:
            return
        try:
            page = self._tab_controller.get_active_page()
            context = page.context
            storage_state = await context.storage_state()
        except Exception as exc:
            logger.warning("Auto-save skipped (cannot access browser context): %s", exc)
            return

        active_origin = origin_of(page.url)
        cookies = storage_state.get("cookies", [])
        for domain in self._auto_restore_domains:
            try:
                has_cookies = any(SessionPersistence.is_cookie_for_domain(c.get("domain", ""), domain) for c in cookies)
                if not has_cookies:
                    continue
                entry = await persistence.load_entry(domain)
                if entry is None and domain in self._seen_vault_domains:
                    continue

                bound_origin = entry.origin if entry is not None else None
                origin = bound_origin or active_origin
                origin_loaded = origin in origin_visit_log(context)
                result = await persistence.save(
                    context, domain, origin, origin_loaded=origin_loaded, unless_deleted=True
                )
                if result.startswith("Error:"):
                    logger.warning("Auto-save skipped for %s: %s", domain, result)
                    continue
                logger.info("Auto-saved session for domain: %s", domain)
            except Exception as exc:
                logger.warning("Auto-save failed for %s: %s", domain, exc)

    async def _initialize_components(self) -> None:
        """Initialize components (Navigator integration rate-limiting, circuit breaker and smart wait)."""
        page = self._tab_controller.get_active_page()
        tab_id = self._tab_controller.get_active_tab_id()

        self._navigator = Navigator(
            page,
            throttle=self._browser_pool.throttle_strategy,
            circuit_breaker=self._browser_pool.circuit_breaker,
            wait_config=self._browser_pool.config.navigation_wait,
            allow_private_networks=self._allow_private_networks,
        )
        self._snapshot_manager = SnapshotManager(page)

        last_snapshot_url = self._tab_controller.get_snapshot_url(tab_id)
        self._interactor = Interactor(
            page, last_snapshot_url=last_snapshot_url, humanize=self._browser_pool.config.humanize
        )
        self._extractor = Extractor(page)

        if not self._auto_restored and self._auto_restore_domains and self._persistence:
            self._auto_restored = True
            for domain in self._auto_restore_domains:
                try:
                    await self._persistence.restore(page.context, domain)
                    await self._note_vault_session(domain)
                    logger.info(f"Auto-restored session for domain: {domain}")
                except Exception as e:
                    logger.error(f"Failed to auto-restore domain {domain}: {e}")

        if self._recording_manager is None:
            self._recording_manager = RecordingManager()

        self._network_logger.start_capture(page)
        self._console_logger.start_capture(page)
        await self._network_intelligence.attach(page)

        if self._download_manager is not None:
            self._download_manager.attach(page)

        self._dialog_manager.attach(page)
        self._tab_controller.attach_popup_listener(page)

    async def _ensure_components(self) -> None:
        """Ensure components are initialized and bound to the current active page."""
        if self._navigator is None:
            await self._initialize_components()
            return
        current_page = self._tab_controller.get_active_page()
        if self._navigator._page is not current_page:
            await self._initialize_components()

    def _require_navigator(self) -> Navigator:
        """Ensure Navigator is initialized and return it.

        Returns:
            Navigator instance

        Raises:
            RuntimeError: If Navigator is not initialized
        """
        if self._navigator is None:
            raise RuntimeError("Navigator not initialized. Call new_tab() or navigate() first.")
        return self._navigator

    def _require_snapshot_manager(self) -> SnapshotManager:
        """Ensure SnapshotManager is initialized and return it.

        Returns:
            SnapshotManager instance

        Raises:
            RuntimeError: If SnapshotManager is not initialized
        """
        if self._snapshot_manager is None:
            raise RuntimeError("SnapshotManager not initialized. Call new_tab() first.")
        return self._snapshot_manager

    def _require_interactor(self) -> Interactor:
        """Ensure Interactor is initialized and return it.

        Returns:
            Interactor instance

        Raises:
            RuntimeError: If Interactor is not initialized
        """
        if self._interactor is None:
            raise RuntimeError("Interactor not initialized. Call new_tab() first.")
        return self._interactor

    def _require_extractor(self) -> Extractor:
        """Ensure Extractor is initialized and return it.

        Returns:
            Extractor instance

        Raises:
            RuntimeError: If Extractor is not initialized
        """
        if self._extractor is None:
            raise RuntimeError("Extractor not initialized. Call new_tab() first.")
        return self._extractor
