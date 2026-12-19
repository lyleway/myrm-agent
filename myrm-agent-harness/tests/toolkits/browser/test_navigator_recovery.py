"""Unit tests for Navigator: timeout rescue, post-navigation soft failures, throttle and circuit breaker."""

from collections.abc import Awaitable, Callable
from unittest.mock import AsyncMock, MagicMock

import pytest

from myrm_agent_harness.toolkits.browser.navigation import Navigator
from tests.toolkits.browser._navigator_doubles import create_mock_page

NavigationResult = tuple[str, str, int]


class TestNavigatorTimeoutRescue:
    """A navigation that outlives its budget is stopped; a committed document is kept."""

    @staticmethod
    def _goto_that_commits_then_times_out(mock_page: MagicMock, committed_url: str, error: Exception):
        async def goto(*args: object, **kwargs: object) -> None:
            mock_page.url = committed_url  # the document committed, then the deadline hit
            raise error

        return goto

    @pytest.mark.asyncio
    async def test_builtin_timeout_keeps_committed_document(self, monkeypatch):
        """builtins.TimeoutError after the document committed: partial content is kept (status 200)."""
        mock_page = create_mock_page("about:blank", 200, "Slow Page")
        navigator = Navigator(mock_page)
        monkeypatch.setattr(
            "myrm_agent_harness.toolkits.browser.navigation.ssrf_guard.goto_with_ssrf_guard",
            self._goto_that_commits_then_times_out(mock_page, "https://example.com", TimeoutError("timed out")),
        )

        title, final_url, status = await navigator.goto("https://example.com")

        assert title == "Slow Page"
        assert final_url == "https://example.com"
        assert status == 200
        # No CDP session on the double, so the load is stopped page-side, then liveness is proven.
        assert [call.args[0] for call in mock_page.evaluate.await_args_list] == ["window.stop()", "1"]

    @pytest.mark.asyncio
    async def test_patchright_timeout_keeps_committed_document(self, monkeypatch):
        """patchright TimeoutError after the document committed is settled the same way."""
        from patchright.async_api import TimeoutError as PlaywrightTimeoutError

        mock_page = create_mock_page("about:blank", 200, "Slow Page")
        navigator = Navigator(mock_page)
        monkeypatch.setattr(
            "myrm_agent_harness.toolkits.browser.navigation.ssrf_guard.goto_with_ssrf_guard",
            self._goto_that_commits_then_times_out(
                mock_page, "https://example.com", PlaywrightTimeoutError("page.goto: Timeout 30000ms exceeded")
            ),
        )

        title, final_url, status = await navigator.goto("https://example.com")

        assert (title, final_url, status) == ("Slow Page", "https://example.com", 200)

    @pytest.mark.asyncio
    async def test_timeout_without_commit_raises_navigation_error(self, monkeypatch):
        """Nothing committed: the previous document is not the requested page, so the call fails."""
        from myrm_agent_harness.toolkits.browser.exceptions import BrowserNavigationError
        from myrm_agent_harness.toolkits.browser.utils.proxy_error import is_proxy_error

        mock_page = create_mock_page("about:blank", 200, "Previous Page")
        navigator = Navigator(mock_page)

        async def stalled(*args, **kwargs):
            raise TimeoutError("navigation timed out")

        monkeypatch.setattr("myrm_agent_harness.toolkits.browser.navigation.ssrf_guard.goto_with_ssrf_guard", stalled)

        with pytest.raises(BrowserNavigationError) as exc_info:
            await navigator.goto("https://example.com")

        assert isinstance(exc_info.value.__cause__, TimeoutError)
        assert exc_info.value.diagnostic_info["url"] == "https://example.com"
        # The session retry loop restarts the browser on proxy-looking errors; a stalled server is not one.
        assert not is_proxy_error(exc_info.value)

    @pytest.mark.asyncio
    async def test_timeout_on_unresponsive_page_raises_page_unresponsive(self, monkeypatch):
        """A page that cannot answer a trivial evaluation after the abort cannot be reused."""
        from myrm_agent_harness.toolkits.browser.utils.page_health import PageUnresponsiveError
        from myrm_agent_harness.toolkits.browser.utils.proxy_error import is_proxy_error

        mock_page = create_mock_page("about:blank", 200, "Wedged")
        mock_page.evaluate = AsyncMock(side_effect=RuntimeError("renderer is wedged"))
        navigator = Navigator(mock_page)

        async def stalled(*args, **kwargs):
            raise TimeoutError("navigation timed out")

        monkeypatch.setattr("myrm_agent_harness.toolkits.browser.navigation.ssrf_guard.goto_with_ssrf_guard", stalled)

        with pytest.raises(PageUnresponsiveError) as exc_info:
            await navigator.goto("https://example.com")

        assert not is_proxy_error(exc_info.value)

    @pytest.mark.asyncio
    async def test_non_timeout_error_still_raises(self, monkeypatch):
        """Non-timeout errors propagate (wrapped with original cause, not swallowed)."""
        from myrm_agent_harness.toolkits.browser.exceptions import BrowserNavigationError

        mock_page = create_mock_page("https://example.com", 200, "Test Page")
        navigator = Navigator(mock_page)

        async def raise_runtime(*args, **kwargs):
            raise RuntimeError("unexpected failure")

        monkeypatch.setattr(
            "myrm_agent_harness.toolkits.browser.navigation.ssrf_guard.goto_with_ssrf_guard",
            raise_runtime,
        )

        with pytest.raises(BrowserNavigationError) as exc_info:
            await navigator.goto("https://example.com")

        assert isinstance(exc_info.value.__cause__, RuntimeError)
        assert "unexpected failure" in str(exc_info.value)


class TestNavigatorPostNavigationSoftFailures:
    """Wait-timeout soft rescue."""

    @pytest.mark.asyncio
    async def test_wait_timeout_soft_rescue(self, monkeypatch):
        """A page that navigated but never becomes ready still returns content (no raise)."""
        mock_page = create_mock_page("https://example.com", 200, "Partial Page")
        navigator = Navigator(mock_page)

        async def wait_timeout(*args, **kwargs):
            raise TimeoutError("wait timed out")

        monkeypatch.setattr(
            "myrm_agent_harness.toolkits.browser.navigation.wait_for_page_ready",
            wait_timeout,
        )

        title, _final_url, status = await navigator.goto("https://example.com")

        assert title == "Partial Page"
        assert status == 200


class TestNavigatorProtection:
    """Throttle and circuit breaker integration in goto."""

    @pytest.mark.asyncio
    async def test_circuit_breaker_open_blocks_goto(self):
        """An OPEN domain circuit breaker raises CircuitBreakerOpenError before navigation."""
        from myrm_agent_harness.toolkits.browser.pool.circuit_breaker import (
            CircuitBreakerOpenError,
        )

        mock_page = create_mock_page("https://example.com", 200, "Test Page")
        breaker = MagicMock()
        breaker.get_state.return_value = "OPEN"
        navigator = Navigator(mock_page, circuit_breaker=breaker)

        with pytest.raises(CircuitBreakerOpenError, match="Circuit breaker is OPEN"):
            await navigator.goto("https://example.com")

        breaker.get_state.assert_called_once()
        mock_page.goto.assert_not_called()

    @pytest.mark.asyncio
    async def test_throttle_called_around_navigation(self):
        """Throttle before_navigate/record_response wrap the navigation."""
        mock_page = create_mock_page("https://example.com", 200, "Test Page")
        throttle = MagicMock()
        throttle.before_navigate = AsyncMock()
        throttle.record_response = MagicMock()
        navigator = Navigator(mock_page, throttle=throttle)

        title, _final_url, status = await navigator.goto("https://example.com")

        assert title == "Test Page"
        assert status == 200
        throttle.before_navigate.assert_awaited_once_with("https://example.com")
        throttle.record_response.assert_called_once()
        args = throttle.record_response.call_args[0]
        assert args[0] == "https://example.com"
        assert args[1] is True

    @pytest.mark.asyncio
    async def test_circuit_breaker_closed_runs_the_navigation_through_the_breaker(self):
        """A CLOSED domain circuit breaker is handed the navigation; what it returns is what goto returns."""
        mock_page = create_mock_page("https://example.com", 200, "Test Page")

        async def run_delegate(url: str, delegate: Callable[[], Awaitable[NavigationResult]]) -> NavigationResult:
            return await delegate()

        breaker = MagicMock()
        breaker.get_state.return_value = "CLOSED"
        breaker.call = AsyncMock(side_effect=run_delegate)
        navigator = Navigator(mock_page, circuit_breaker=breaker)

        title, final_url, status = await navigator.goto("https://example.com")

        assert title == "Test Page"
        assert final_url == "https://example.com"
        assert status == 200
        breaker.get_state.assert_called_once()
        breaker.call.assert_awaited_once()
        assert breaker.call.await_args.args[0] == "https://example.com"
        mock_page.goto.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_wait_non_timeout_error_propagates(self, monkeypatch):
        """A non-timeout page-ready failure is re-raised, not rescued."""
        mock_page = create_mock_page("https://example.com", 200, "Test Page")
        navigator = Navigator(mock_page)

        async def wait_error(*args, **kwargs):
            raise RuntimeError("page ready failed")

        monkeypatch.setattr(
            "myrm_agent_harness.toolkits.browser.navigation.wait_for_page_ready",
            wait_error,
        )

        with pytest.raises(RuntimeError, match="page ready failed"):
            await navigator.goto("https://example.com")
