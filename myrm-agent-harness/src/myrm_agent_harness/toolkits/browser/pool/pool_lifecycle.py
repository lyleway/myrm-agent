"""Lifecycle of the global pool: the background health and eviction loop, closing a browser, shutdown and hot reload.

[INPUT]
- .browser_launcher::BrowserInstance, BrowserLauncher (POS: browser instance metadata and its launcher)
- .config::BrowserEngine, BrowserPoolConfig, LaunchMode (POS: pool configuration)
- .context_factory::ContextFactory (POS: rebuilt when the proxy pool is replaced)
- .driver_leftovers::terminate_driver_browsers (POS: ends the browsers a dead driver left running)
- .egress_guard::EgressGuard (POS: connection guard of the launched browsers; stopped at shutdown, kept across a proxy hot reload)
- .proxy::ProxyPool (POS: proxy pool that can be replaced while the pool runs)
- ..exceptions::BrowserPoolClosedError (POS: raised for work asked of a pool that was shut down)
- ..utils.page_health::is_driver_closed_error (POS: tells a close that failed on an exited Playwright driver from other failures)

[OUTPUT]
- PoolLifecycleMixin: lifecycle loop, `_close_browser_instance`, `shutdown`, `_raise_if_closed`, `update_proxy_pool`, `update_remote_endpoint` for GlobalBrowserPool

[POS]
Everything that starts, ends or reconfigures the pool as a whole. The loop runs the crash watchdog's tick every 30 s
and stops on its own when the pool is empty; closing an instance closes its page pools and contexts first and the
browser itself only when the pool launched it (a user's browser is never closed on the user's behalf). A launched
browser whose driver has exited cannot be closed that way, so its processes are ended instead. A close the driver does
not answer (a page stuck in a script loop can keep it silent) is waited for 5 s and then left running, never cancelled:
patchright's cancel path waits for the driver's answer again. Shutdown goes on to stop the driver, which ends that
browser and fails the call left running. Shutdown ends the egress
guard last, after the browsers whose connections it carried, and leaves the pool closed for good: a caller that still
holds it gets `BrowserPoolClosedError` (`_raise_if_closed`) and the loop is not started again, because a late call
would otherwise relaunch browsers that nothing closes again.
"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import logging
from collections.abc import Sequence
from typing import TYPE_CHECKING

from ..exceptions import BrowserPoolClosedError
from ..utils.page_health import is_driver_closed_error
from .browser_launcher import BrowserInstance, BrowserLauncher
from .config import BrowserEngine, BrowserPoolConfig, LaunchMode
from .context_factory import ContextFactory
from .driver_leftovers import terminate_driver_browsers

if TYPE_CHECKING:
    from .egress_guard import EgressGuard
    from .proxy import ProxyPool

logger = logging.getLogger(__name__)

# The driver closes a healthy browser's contexts, and then the browser, in well under a second. One that stays silent
# (a page stuck in a script loop can keep it so) is waited for this long each time, so a close costs at most twice this.
_CLOSE_BUDGET_S = 5.0


def _read_outcome(task: asyncio.Future[None]) -> None:
    """Read a close's outcome: a failure arriving after the pool stopped waiting is not "never retrieved"."""
    if not task.cancelled():
        task.exception()


async def _finished_within(closes: Sequence[asyncio.Future[None]], budget_s: float) -> bool:
    """Whether every close finished within ``budget_s`` seconds; one that did not is left running, never cancelled.

    ``asyncio.wait_for`` would cancel it, and patchright's cancel path waits for the driver's answer again: a driver
    that does not answer holds the caller exactly as long as a call without any timeout. A close that is left running
    ends with the driver's answer, or with the driver itself, which ``shutdown`` stops afterwards.
    """
    for close in closes:
        close.add_done_callback(_read_outcome)
    if not closes:
        return True
    _, unanswered = await asyncio.wait(closes, timeout=budget_s)
    return not unanswered


class PoolLifecycleMixin:
    """Background loop, close, shutdown and hot reload for GlobalBrowserPool.

    Requires host class to have:
    - _browsers: list[BrowserInstance]
    - _lock: asyncio.Lock
    - _config: BrowserPoolConfig
    - _launchers / _launch_options: launcher cache and launch options
    - _proxy_pool: ProxyPool | None
    - _egress_guard: EgressGuard | None
    - _context_factory: ContextFactory
    - _lifecycle_task: asyncio.Task[None] | None
    - _closed: whether ``shutdown`` has run
    - _total_acquires / _total_releases: counters reported at shutdown
    """

    _browsers: list[BrowserInstance]
    _lock: asyncio.Lock
    _config: BrowserPoolConfig
    _launchers: dict[tuple[BrowserEngine, LaunchMode], BrowserLauncher]
    _launch_options: dict[str, object]
    _proxy_pool: ProxyPool | None
    _egress_guard: EgressGuard | None
    _context_factory: ContextFactory
    _lifecycle_task: asyncio.Task[None] | None
    _closed: bool
    _total_acquires: int
    _total_releases: int

    if TYPE_CHECKING:

        async def _lifecycle_tick(self) -> None: ...

    def _ensure_lifecycle_loop(self) -> None:
        """Start the lifecycle background loop if not already running (never for a closed pool)."""
        if self._closed or (self._lifecycle_task is not None and not self._lifecycle_task.done()):
            return
        self._lifecycle_task = asyncio.create_task(self._lifecycle_loop())

    def _raise_if_closed(self) -> None:
        """Refuse work on a pool that was shut down, so a late call cannot launch browsers nothing will close."""
        if self._closed:
            raise BrowserPoolClosedError("The browser pool was shut down")

    async def _lifecycle_loop(self) -> None:
        """Background loop: health-check crashed browsers and evict idle ones.

        Runs every 30 seconds. Exits automatically when the pool is empty.
        Health checks are performed outside the lock to avoid blocking acquire/release.
        """
        _lifecycle_interval_seconds = 30

        while True:
            await asyncio.sleep(_lifecycle_interval_seconds)

            if not self._browsers:
                logger.debug("Lifecycle loop: pool empty, stopping")
                return

            try:
                await self._lifecycle_tick()
                if self._proxy_pool:
                    self._proxy_pool.cleanup_expired_sessions()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Lifecycle loop: unexpected error in tick, will retry next cycle")

    async def _close_browser_instance(self, browser_inst: BrowserInstance) -> None:
        """Close a specific browser instance and its contexts.

        A close that fails or times out is only logged: the toolkit holds no browser PID to signal, and a
        process that outlives its launcher is a leftover for Browser Doctor. The exception is a close that fails
        because the driver that launched the browser has exited: nothing can close that browser any more, so the
        browsers of that driver are ended through its token (``driver_leftovers``). A close the driver does not
        answer is not cancelled (see ``_finished_within``), so it ends the wait here and nothing else: stopping the
        driver afterwards (``shutdown``) is what ends that browser.
        """
        for _ctx_key, pool in browser_inst.page_pools.items():
            with contextlib.suppress(Exception):
                await pool.shutdown()

        context_closes = [asyncio.ensure_future(context.close()) for context in browser_inst.contexts.values()]
        if not await _finished_within(context_closes, _CLOSE_BUDGET_S):
            logger.warning("Browser contexts did not close within %g s; the driver is not answering", _CLOSE_BUDGET_S)

        if browser_inst.is_managed:
            browser_inst.expected_close = True  # the disconnect this triggers is ours, not a crash
            browser_close = asyncio.ensure_future(browser_inst.browser.close())
            error: BaseException | None = (
                browser_close.exception()
                if await _finished_within([browser_close], _CLOSE_BUDGET_S)
                else TimeoutError(f"no answer within {_CLOSE_BUDGET_S:g} s")
            )
            if error is not None:
                logger.warning(f"Graceful browser close failed or timed out: {error}")
                if browser_inst.driver_token is not None and is_driver_closed_error(error):
                    await terminate_driver_browsers(browser_inst.driver_token)

    async def shutdown(self) -> None:
        """Close all resources (called at app shutdown); the pool accepts no work afterwards.

        The pool is marked closed before anything is awaited, so no acquisition that starts later can launch a
        browser while the others are being closed.
        """
        self._closed = True
        logger.info(
            f"GlobalBrowserPool shutdown — stats: acquires={self._total_acquires}, "
            f"releases={self._total_releases}, browsers={len(self._browsers)}",
        )

        if self._lifecycle_task and not self._lifecycle_task.done():
            self._lifecycle_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._lifecycle_task
            self._lifecycle_task = None

        async with self._lock:
            for browser_inst in self._browsers:
                # Use our new robust close method instead of direct close
                await self._close_browser_instance(browser_inst)

            self._browsers.clear()

            for launcher in self._launchers.values():
                await launcher.shutdown()
            self._launchers.clear()

        if self._egress_guard is not None:
            await self._egress_guard.stop()

        logger.info("GlobalBrowserPool shutdown completed")

    async def update_proxy_pool(self, proxy_pool: ProxyPool | None) -> None:
        """Hot-reload proxy pool without restarting the browser pool.

        Replaces the internal proxy pool and updates ContextFactory so all
        subsequent ``acquire_page`` calls use the new proxy configuration.
        Also toggles DNS-over-HTTPS launch flag to match the new state.
        """
        async with self._lock:
            self._proxy_pool = proxy_pool
            self._context_factory = ContextFactory(
                proxy_pool=proxy_pool,
                default_emulation=self._config.default_emulation,
                egress_guard=self._egress_guard,
                ignore_https_errors=self._config.ignore_https_errors,
            )
            doh_flag = "--dns-over-https-templates=https://cloudflare-dns.com/dns-query"
            args = list(raw) if isinstance(raw := self._launch_options.get("args"), list) else []
            if proxy_pool and doh_flag not in args:
                args.append(doh_flag)
            elif not proxy_pool:
                args = [a for a in args if a != doh_flag]
            self._launch_options["args"] = args
        logger.info("Proxy pool updated: %s", "enabled" if proxy_pool else "disabled")

    async def update_remote_endpoint(self, ws_url: str | None, headers: dict[str, str] | None = None) -> None:
        """Hot-reload remote WebSocket endpoint without restarting the pool.

        Replaces the frozen config with a new instance and evicts any cached REMOTE launcher
        so the next acquire_page(..., launch_mode_preference=REMOTE) picks up the new endpoint.
        """
        async with self._lock:
            self._config = dataclasses.replace(self._config, remote_ws_endpoint=ws_url, remote_ws_headers=headers)
            stale_keys = [k for k in self._launchers if k[1] == LaunchMode.REMOTE]
            for key in stale_keys:
                launcher = self._launchers.pop(key)
                await launcher.shutdown()
        logger.info("Remote endpoint updated: %s", "configured" if ws_url else "cleared")
