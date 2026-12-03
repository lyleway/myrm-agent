"""How a pool ends: resource close failures during shutdown, the exit hook, and the SIGTERM handler."""

import asyncio
import signal
import threading
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from myrm_agent_harness.toolkits.browser.pool import BrowserInstance, ContextType, GlobalBrowserPool
from tests.toolkits.browser._browser_available import chromium_available

requires_browser = pytest.mark.skipif(
    not chromium_available(), reason="Chromium/Patchright not installed in this environment"
)


# =============================================================================
# Shutdown error handling
# =============================================================================


@requires_browser
@pytest.mark.integration
@pytest.mark.asyncio
async def test_shutdown_with_context_close_exception() -> None:
    """Test shutdown handles context.close exception gracefully."""
    pool = GlobalBrowserPool(max_browsers=1)

    _page, _ctx_key = await pool.acquire_page(ContextType.CRAWL)

    for inst in pool._browsers:
        for ctx in inst.contexts.values():
            ctx.close = AsyncMock(side_effect=RuntimeError("Close failed"))

    await pool.shutdown()

    assert len(pool._browsers) == 0


@requires_browser
@pytest.mark.integration
@pytest.mark.asyncio
async def test_shutdown_with_browser_close_exception() -> None:
    """Test shutdown handles browser.close exception gracefully."""
    pool = GlobalBrowserPool(max_browsers=1)

    _page, _ctx_key = await pool.acquire_page(ContextType.CRAWL)

    for inst in pool._browsers:
        inst.browser.close = AsyncMock(side_effect=RuntimeError("Browser close failed"))

    await pool.shutdown()

    assert len(pool._browsers) == 0


@requires_browser
@pytest.mark.integration
@pytest.mark.asyncio
async def test_shutdown_with_playwright_stop_exception() -> None:
    """Test shutdown handles playwright.stop exception gracefully."""
    pool = GlobalBrowserPool(max_browsers=1)

    _page, _ctx_key = await pool.acquire_page(ContextType.CRAWL)

    launcher = pool._get_launcher(pool._config.engine)
    if launcher._playwright:
        launcher._playwright.stop = AsyncMock(side_effect=RuntimeError("Playwright stop failed"))

    await pool.shutdown()

    assert launcher._playwright is None


# =============================================================================
# Global pool cleanup (atexit hook)
# =============================================================================


def test_cleanup_global_pool_no_pool() -> None:
    """Test _cleanup_global_pool handles no global pool."""
    from myrm_agent_harness.toolkits.browser.pool.singleton import _cleanup_global_pool, _global_pool

    original_pool = _global_pool

    try:
        import myrm_agent_harness.toolkits.browser.pool.singleton as pool_module

        pool_module._global_pool = None

        _cleanup_global_pool()

    finally:
        import myrm_agent_harness.toolkits.browser.pool.singleton as pool_module

        pool_module._global_pool = original_pool


def test_cleanup_global_pool_with_running_loop() -> None:
    """Test _cleanup_global_pool with running event loop."""
    from unittest.mock import MagicMock, patch

    from myrm_agent_harness.toolkits.browser.pool.singleton import _cleanup_global_pool

    mock_loop = MagicMock()
    mock_loop.is_running = MagicMock(return_value=True)

    def _consume_task(coro: object) -> None:
        coro.close()  # type: ignore[attr-defined]

    mock_loop.create_task = MagicMock(side_effect=_consume_task)

    with patch("myrm_agent_harness.toolkits.browser.pool.singleton._global_pool") as mock_pool:
        mock_pool.shutdown = AsyncMock()

        with patch("asyncio.get_running_loop", return_value=mock_loop):
            _cleanup_global_pool()

            mock_loop.create_task.assert_called_once()


def test_cleanup_global_pool_no_running_loop() -> None:
    """Test _cleanup_global_pool with no running loop."""
    from unittest.mock import patch

    from myrm_agent_harness.toolkits.browser.pool.singleton import _cleanup_global_pool

    with patch("myrm_agent_harness.toolkits.browser.pool.singleton._global_pool") as mock_pool:
        mock_pool.shutdown = AsyncMock()

        def _consume(coro: object) -> None:
            coro.close()  # type: ignore[attr-defined]

        with (
            patch("asyncio.get_running_loop", side_effect=RuntimeError("No loop")),
            patch("asyncio.run") as mock_run,
        ):
            mock_run.side_effect = _consume
            _cleanup_global_pool()

            mock_run.assert_called_once()


def test_cleanup_global_pool_closes_a_healthy_pool_on_its_own_loop() -> None:
    """A pool that can shut down is closed for real, before the exit hook returns."""
    import myrm_agent_harness.toolkits.browser.pool.singleton as pool_module

    pool = GlobalBrowserPool(max_browsers=1)
    pool.shutdown = AsyncMock()  # type: ignore[method-assign]

    with patch.object(pool_module, "_global_pool", pool):
        pool_module._cleanup_global_pool()

    pool.shutdown.assert_awaited_once()


def test_cleanup_global_pool_does_not_block_exit_when_the_browser_connection_belongs_to_a_closed_loop(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Closing a context waits on futures of the loop that launched the browser; that loop is closed.

    Mirrors patchright's ``Channel._inner_send``: the wait can never be answered, and its cancel path
    (``Connection._abort``) waits on the same futures again, so no timeout can free it. The exit hook
    must give up at its deadline instead of hanging the interpreter. The abandoned worker is a daemon
    thread; the test releases it once the hook has returned, so no thread or event loop outlives the
    test in the shared pytest process.
    """
    import time

    import myrm_agent_harness.toolkits.browser.pool.singleton as pool_module

    connection_loop = asyncio.new_event_loop()
    unanswered = connection_loop.create_future()
    connection_loop.close()

    abandoned: list[tuple[threading.Thread, asyncio.AbstractEventLoop, asyncio.Future[None]]] = []

    class _ContextOnClosedConnection:
        async def close(self) -> None:
            loop = asyncio.get_running_loop()
            release = loop.create_future()
            abandoned.append((threading.current_thread(), loop, release))
            try:
                await asyncio.wait({unanswered, release}, return_when=asyncio.FIRST_COMPLETED)
            except asyncio.CancelledError:
                await asyncio.wait({unanswered, release}, return_when=asyncio.FIRST_COMPLETED)
                raise

    pool = GlobalBrowserPool(max_browsers=1)
    pool._browsers.append(
        BrowserInstance(
            browser=MagicMock(),
            contexts={"crawl": _ContextOnClosedConnection()},  # type: ignore[dict-item]
            is_managed=False,
        ),
    )

    try:
        started = time.monotonic()
        with (
            patch.object(pool_module, "_global_pool", pool),
            patch.object(pool_module, "_EXIT_SHUTDOWN_DEADLINE_SECONDS", 0.5),
            caplog.at_level("WARNING", logger=pool_module.logger.name),
        ):
            pool_module._cleanup_global_pool()

        assert time.monotonic() - started < 10
        assert "did not finish within" in caplog.text
    finally:
        # ``unanswered`` is never answered; only this test-owned future ends the wait, which lets the
        # worker's private loop close and its thread end.
        for worker, loop, release in abandoned:
            loop.call_soon_threadsafe(release.set_result, None)
            worker.join(timeout=5)
            assert not worker.is_alive()


def test_sigterm_handler_calls_cleanup() -> None:
    """Test SIGTERM handler calls _cleanup_global_pool."""
    from myrm_agent_harness.toolkits.browser.pool.singleton import _sigterm_handler

    with patch("myrm_agent_harness.toolkits.browser.pool.singleton._cleanup_global_pool") as mock_cleanup:
        _sigterm_handler(signal.SIGTERM, None)
        mock_cleanup.assert_called_once()


def test_signal_registration_value_error() -> None:
    """测试signal注册ValueError被捕获（覆盖line 392-393）"""
    import sys

    # 保存原始模块
    original_module = sys.modules.get("myrm_agent_harness.toolkits.browser.pool.singleton")

    try:
        if "myrm_agent_harness.toolkits.browser.pool.singleton" in sys.modules:
            del sys.modules["myrm_agent_harness.toolkits.browser.pool.singleton"]

        original_signal = signal.signal

        def mock_signal(sig: int, handler: object) -> object:
            if sig == signal.SIGTERM:
                raise ValueError("Cannot set signal handler")
            return original_signal(sig, handler)

        with patch("signal.signal", side_effect=mock_signal):
            import myrm_agent_harness.toolkits.browser.pool.singleton

            assert myrm_agent_harness.toolkits.browser.pool.singleton is not None

    finally:
        if original_module:
            sys.modules["myrm_agent_harness.toolkits.browser.pool.singleton"] = original_module
