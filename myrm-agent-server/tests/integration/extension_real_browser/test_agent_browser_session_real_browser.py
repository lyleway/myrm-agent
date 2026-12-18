"""The Agent's BrowserSession on the user's own browser, through the production pool, bridge, relay and extension.

[INPUT]
- conftest::stack (POS: the unpacked extension connected to the production bridge, plus a login-gated fixture site)
- tests.support.extension_real_browser::RealExtensionStack.agent_session (POS: BrowserSession on the production browser pool)

[OUTPUT]
- what the Agent's browsing tools do in the user's signed-in browser: navigate, read, click, take a screenshot; where
  they are stopped; one connection for all tabs of a session; switching between its tabs reads the one behind without
  moving what the user sees; a closed tab is closed in the user's browser; which tabs they leave behind (none, once the
  session ends)

[POS]
The top of the end-to-end proof: the harness's own context options, page pool and session logic run against the real
extension, so a harness option the extension cannot honour fails here instead of in the user's browser.
"""

from __future__ import annotations

import base64

import pytest
from myrm_agent_harness.toolkits.browser.exceptions import BrowserNavigationError
from myrm_agent_harness.toolkits.browser.session import BrowserSession

from tests.support.extension_real_browser import INTRANET_HOST, OTHER_HOST, RealExtensionStack, wait_until

pytestmark = pytest.mark.e2e

JPEG_SIGNATURE = b"\xff\xd8\xff"


async def _ref_named(session: BrowserSession, name: str) -> str:
    snapshot = await session.snapshot()
    return next(ref for ref, info in snapshot.refs.items() if info.name == name)


async def _screenshot(session: BrowserSession) -> bytes:
    return base64.b64decode(await session.extract_screenshot())


async def test_session_navigates_to_a_signed_in_page_and_reads_it(stack: RealExtensionStack) -> None:
    await stack.log_in(INTRANET_HOST)
    await stack.authorize([INTRANET_HOST])

    async with stack.agent_session() as session:
        result = await session.navigate(stack.site.url(INTRANET_HOST, "/secret"))

        assert "Secret" in result
        assert "private-data-42" in (await session.snapshot()).aria_tree
        assert (await _screenshot(session)).startswith(JPEG_SIGNATURE)


async def test_session_clicks_through_the_signed_in_site(stack: RealExtensionStack) -> None:
    await stack.log_in(INTRANET_HOST)
    await stack.authorize([INTRANET_HOST])

    async with stack.agent_session() as session:
        await session.navigate(stack.site.url(INTRANET_HOST, "/secret"))
        await session.interact("click", await _ref_named(session, "Orders"))
        await session.get_active_page().wait_for_selector("#orders")
        await session.interact("click", await _ref_named(session, "Confirm"))

        assert await session.get_active_page().title() == "confirmed"


async def test_session_is_stopped_at_a_domain_the_user_did_not_authorize(stack: RealExtensionStack) -> None:
    await stack.authorize([INTRANET_HOST])

    async with stack.agent_session() as session:
        with pytest.raises(BrowserNavigationError, match="not authorized"):
            await session.navigate(stack.site.url(OTHER_HOST, "/secret"))


async def test_session_leaves_no_tab_of_its_own_behind_and_keeps_the_users(stack: RealExtensionStack) -> None:
    user_tab = await stack.log_in(INTRANET_HOST)
    await stack.authorize([INTRANET_HOST])
    tabs_before = sorted(stack.browser.user_tab_urls())

    async with stack.agent_session() as session:
        await session.navigate(stack.site.url(INTRANET_HOST, "/secret"))
        await session.new_tab()
        await session.navigate(stack.site.url(INTRANET_HOST, "/orders"))
        assert len(stack.browser.user_tab_urls()) == len(tabs_before) + 2

    async def only_the_users_tabs_remain() -> bool:
        return sorted(stack.browser.user_tab_urls()) == tabs_before

    await wait_until(only_the_users_tabs_remain, "the Agent's tabs to close with its session")
    assert not user_tab.is_closed()


async def test_session_switches_between_its_tabs_without_moving_the_users_view(stack: RealExtensionStack) -> None:
    await stack.log_in(INTRANET_HOST)
    await stack.authorize([INTRANET_HOST])

    async with stack.agent_session() as session:
        await session.navigate(stack.site.url(INTRANET_HOST, "/secret"))
        first_tab = session.get_active_tab_id()
        await session.new_tab()
        await session.navigate(stack.site.url(INTRANET_HOST, "/orders"))
        users_view = await stack.browser.users_view()
        assert users_view.active_url.endswith("/orders")  # the tab the Agent opened last is the one in front

        await session.switch_tab(first_tab)

        assert "private-data-42" in (await session.snapshot()).aria_tree  # the earlier tab is readable while behind
        assert (await _screenshot(session)).startswith(JPEG_SIGNATURE)
        assert await stack.browser.users_view() == users_view


async def test_session_tabs_share_one_connection_and_a_closed_tab_is_closed_in_the_users_browser(
    stack: RealExtensionStack,
) -> None:
    user_tab = await stack.log_in(INTRANET_HOST)
    await stack.authorize([INTRANET_HOST])
    secret, orders = stack.site.url(INTRANET_HOST, "/secret"), stack.site.url(INTRANET_HOST, "/orders")
    users_tabs = sorted(stack.browser.user_tab_urls())

    async with stack.agent_pool() as pool, stack.agent_session(pool) as session:
        await session.navigate(secret)
        await session.new_tab()
        await session.navigate(orders)

        assert pool.stats["total_browsers"] == 1
        assert pool.stats["total_contexts"] == 1

        await session.close_tab("tab1")

        async def the_closed_tab_is_gone() -> bool:
            return orders not in stack.browser.user_tab_urls()

        await wait_until(the_closed_tab_is_gone, "the closed tab to disappear from the user's browser")
        assert secret in stack.browser.user_tab_urls()

        await session.close()

        async def only_the_users_tabs_remain() -> bool:
            return sorted(stack.browser.user_tab_urls()) == users_tabs

        await wait_until(only_the_users_tabs_remain, "the Agent's last tab to close with its session")
        assert not user_tab.is_closed()
