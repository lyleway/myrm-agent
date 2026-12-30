"""BrowserSession.restart: the browsers it closes, the state it carries over and the page it reopens."""

from __future__ import annotations

import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from myrm_agent_harness.toolkits.browser.pool import ContextType
from myrm_agent_harness.toolkits.browser.session import BrowserSession
from myrm_agent_harness.toolkits.browser.session import browser_session_lifecycle_mixin as lifecycle
from myrm_agent_harness.toolkits.browser.session.origin_visits import track_origin_visits
from tests.toolkits.browser._browser_session_fakes import _FakePage, _FakePool

_ORIGIN = "https://example.com"
_COOKIE = {"name": "sid", "value": "1", "domain": "example.com", "path": "/"}
_ITEM = {"name": "theme", "value": "dark"}


class _BrowserInstance:
    """What the pool keeps of a launched browser: its contexts and the handle on its process."""

    def __init__(self, *, contexts: int, close_error: Exception | None = None) -> None:
        self.engine = "chromium_patchright"
        self.contexts = [object()] * contexts
        self.expected_close = False
        self.browser = SimpleNamespace(close=AsyncMock(side_effect=close_error))


class _BrowserPool(_FakePool):
    def __init__(self, *instances: _BrowserInstance) -> None:
        super().__init__()
        self._browsers = list(instances)


class _OpenPage:
    """A page the new context already holds."""

    def __init__(self, url: str, evaluate_error: Exception | None = None) -> None:
        self.url = url
        self.evaluate = AsyncMock(side_effect=evaluate_error)


async def _open(pool: _FakePool) -> BrowserSession:
    session = BrowserSession(pool, ContextType.AGENT, allow_private_networks=True)
    await session.new_tab()
    return session


class TestEmptyBrowsers:
    async def test_browsers_left_without_a_context_are_closed_and_dropped(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        idle = _BrowserInstance(contexts=0)
        busy = _BrowserInstance(contexts=1)
        stuck = _BrowserInstance(contexts=0, close_error=RuntimeError("process gone"))
        pool = _BrowserPool(idle, busy, stuck)
        session = await _open(pool)

        with caplog.at_level(logging.INFO, logger=lifecycle.logger.name):
            await session.restart(restore_url=False)

        assert pool._browsers == [busy]
        assert (idle.expected_close, stuck.expected_close, busy.expected_close) == (True, True, False)
        idle.browser.close.assert_awaited_once()
        busy.browser.close.assert_not_awaited()
        assert "Error closing browser process: process gone" in caplog.text

    async def test_a_pool_that_cannot_be_inspected_does_not_stop_the_restart(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        session = await _open(_FakePool())

        with caplog.at_level(logging.WARNING, logger=lifecycle.logger.name):
            message = await session.restart(restore_url=False)

        assert message == "Successfully restarted browser session with engine 'default'."
        assert "Failed to close empty browser instance during restart" in caplog.text
        assert len(session.list_tabs()) == 1


class TestStateMigration:
    async def test_cookies_and_local_storage_of_the_old_page_reach_the_new_one(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        pool = _BrowserPool()
        session = await _open(pool)
        session._tab_controller.get_active_page().context.storage_state = AsyncMock(
            return_value={
                "cookies": [_COOKIE],
                "origins": [
                    {"origin": _ORIGIN, "localStorage": [_ITEM]},
                    {"origin": "https://nothing.test", "localStorage": []},
                ],
            }
        )
        open_here = _OpenPage(f"{_ORIGIN}/account")
        destroyed = _OpenPage(f"{_ORIGIN}/broken", evaluate_error=RuntimeError("context destroyed"))
        elsewhere = _OpenPage("https://other.test/")
        new_page = _FakePage()
        track_origin_visits(new_page.context)
        new_page.context.pages = [open_here, destroyed, elsewhere]
        new_page.context.add_cookies = AsyncMock()
        new_page.context.add_init_script = AsyncMock()
        pool._pages = [new_page]

        with caplog.at_level(logging.INFO, logger=lifecycle.logger.name):
            await session.restart(restore_url=False)

        new_page.context.add_cookies.assert_awaited_once_with([_COOKIE])
        script = open_here.evaluate.await_args.args[0]
        assert "theme" in script
        destroyed.evaluate.assert_awaited_once_with(script)
        elsewhere.evaluate.assert_not_awaited()
        new_page.context.add_init_script.assert_awaited_once_with(script)
        assert "Successfully migrated 1 cookies to new engine." in caplog.text
        assert "localStorage evaluate failed for https://example.com: context destroyed" in caplog.text
        assert "Successfully migrated 1 localStorage items to new engine." in caplog.text

    async def test_a_migration_that_fails_is_logged_and_the_restart_still_completes(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        pool = _BrowserPool()
        session = await _open(pool)
        session._tab_controller.get_active_page().context.storage_state = AsyncMock(
            return_value={"cookies": [_COOKIE], "origins": []}
        )
        new_page = _FakePage()
        new_page.context.add_cookies = AsyncMock(side_effect=RuntimeError("cookie store closed"))
        pool._pages = [new_page]

        with caplog.at_level(logging.WARNING, logger=lifecycle.logger.name):
            message = await session.restart(restore_url=False)

        assert message == "Successfully restarted browser session with engine 'default'."
        assert "Failed to migrate session state to the new engine: cookie store closed" in caplog.text


class TestRestoredUrl:
    async def test_the_page_is_reopened_on_the_new_browser(self) -> None:
        session = await _open(_BrowserPool())
        session._tab_controller.get_active_page().url = f"{_ORIGIN}/account"

        with patch.object(session, "navigate", AsyncMock(return_value="Navigated")) as navigate:
            message = await session.restart()

        navigate.assert_awaited_once_with(f"{_ORIGIN}/account")
        assert message == "Successfully restarted browser session with engine 'default' and restored URL."

    async def test_a_page_that_cannot_be_reopened_is_reported_not_raised(self) -> None:
        session = await _open(_BrowserPool())
        session._tab_controller.get_active_page().url = f"{_ORIGIN}/account"

        with patch.object(session, "navigate", AsyncMock(side_effect=RuntimeError("net::ERR_TIMED_OUT"))):
            message = await session.restart()

        assert message == "Restarted browser session, but failed to restore URL"
