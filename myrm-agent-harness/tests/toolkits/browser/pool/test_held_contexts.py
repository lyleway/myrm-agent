"""held_contexts lists the contexts a sign-out must clear: those of the pool's connected browsers, never the user's own."""

from __future__ import annotations

from unittest.mock import MagicMock

from myrm_agent_harness.toolkits.browser.pool import GlobalBrowserPool
from myrm_agent_harness.toolkits.browser.pool.browser_launcher import BrowserInstance
from myrm_agent_harness.toolkits.browser.pool.extension_bridge import ExtensionBrowserInstance


def test_the_contexts_of_every_connected_browser_are_held() -> None:
    pool = GlobalBrowserPool(max_browsers=2)
    first, second = MagicMock(), MagicMock()
    pool._browsers.append(BrowserInstance(browser=MagicMock(), contexts={"a": first}))
    pool._browsers.append(BrowserInstance(browser=MagicMock(), contexts={"b": second}))

    assert pool.held_contexts() == [first, second]


def test_a_browser_that_is_closing_or_gone_holds_nothing_to_sign_out() -> None:
    pool = GlobalBrowserPool(max_browsers=2)
    pool._browsers.append(BrowserInstance(browser=MagicMock(), contexts={"a": MagicMock()}, expected_close=True))
    pool._browsers.append(BrowserInstance(browser=MagicMock(), contexts={"b": MagicMock()}, _disconnected=True))

    assert pool.held_contexts() == []


def test_the_users_own_browser_through_the_extension_is_never_held() -> None:
    pool = GlobalBrowserPool(max_browsers=1)
    user_browser = ExtensionBrowserInstance(browser=MagicMock())
    user_browser.contexts["user"] = MagicMock()
    pool._browsers.append(user_browser)

    assert pool.held_contexts() == []
