"""TabController unit tests: error paths and popup capture on a mock pool, with no browser.

The lifecycle callbacks are in test_tab_controller_callbacks.py, the tests that drive a real Chromium in
test_tab_controller_real_browser.py.
"""

from unittest.mock import AsyncMock, MagicMock

import pytest

from tests.toolkits.browser._tab_controller_doubles import add_mock_tab, make_mock_page, make_mock_tc

# =============================================================================
# Popup capture
# =============================================================================


@pytest.mark.asyncio
async def test_attach_popup_listener_idempotent() -> None:
    """attach_popup_listener is idempotent per page instance."""
    tc = make_mock_tc()
    page = make_mock_page()

    tc.attach_popup_listener(page)
    tc.attach_popup_listener(page)

    assert page.on.call_count == 1
    assert id(page) in tc._popup_attached_pages


@pytest.mark.asyncio
async def test_attach_popup_listener_different_pages() -> None:
    """attach_popup_listener registers separately for different pages."""
    tc = make_mock_tc()
    p1, p2 = make_mock_page(), make_mock_page()

    tc.attach_popup_listener(p1)
    tc.attach_popup_listener(p2)

    assert p1.on.call_count == 1
    assert p2.on.call_count == 1
    assert len(tc._popup_attached_pages) == 2


@pytest.mark.asyncio
async def test_on_popup_registers_tab_and_switches() -> None:
    """_on_popup creates a child tab and switches focus to it."""
    tc = make_mock_tc()
    parent_id = await add_mock_tab(tc)

    popup_page = make_mock_page("https://accounts.google.com")
    await tc._on_popup(popup_page)

    assert len(tc._tabs) == 2
    new_tab_id = tc.get_active_tab_id()
    assert new_tab_id != parent_id

    handle = tc._tabs[new_tab_id]
    assert handle.is_popup is True
    assert handle.parent_tab_id == parent_id
    assert handle.page is popup_page
    assert handle.context_key == tc._tabs[parent_id].context_key


@pytest.mark.asyncio
async def test_on_popup_close_switches_to_parent() -> None:
    """_on_popup_close removes popup tab and switches back to parent."""
    tc = make_mock_tc()
    parent_id = await add_mock_tab(tc)

    popup_page = make_mock_page()
    await tc._on_popup(popup_page)
    popup_id = tc.get_active_tab_id()

    tc._on_popup_close(popup_id)

    assert popup_id not in tc._tabs
    assert tc.get_active_tab_id() == parent_id
    assert len(tc._tabs) == 1


@pytest.mark.asyncio
async def test_on_popup_close_fallback_when_parent_gone() -> None:
    """When parent tab is already closed, popup close falls back to another tab."""
    tc = make_mock_tc()
    await add_mock_tab(tc)
    await add_mock_tab(tc)

    popup_page = make_mock_page()
    await tc._on_popup(popup_page)
    popup_id = tc.get_active_tab_id()
    parent_of_popup = tc._tabs[popup_id].parent_tab_id

    tc._tabs.pop(parent_of_popup)

    tc._on_popup_close(popup_id)

    assert popup_id not in tc._tabs
    active = tc._active_tab_id
    assert active is not None
    assert active in tc._tabs


@pytest.mark.asyncio
async def test_close_tab_popup_direct_close() -> None:
    """Closing a popup tab calls page.close() instead of pool.release_page()."""
    tc = make_mock_tc()
    await add_mock_tab(tc)

    popup_page = make_mock_page()
    await tc._on_popup(popup_page)
    popup_id = tc.get_active_tab_id()

    await tc.close_tab(popup_id)

    popup_page.close.assert_awaited_once()
    tc._pool.release_page.assert_not_awaited()


@pytest.mark.asyncio
async def test_close_tab_normal_uses_pool() -> None:
    """Closing a normal tab uses pool.release_page()."""
    tc = make_mock_tc()
    tab_id = await add_mock_tab(tc)

    await tc.close_tab(tab_id)

    tc._pool.release_page.assert_awaited_once()


@pytest.mark.asyncio
async def test_close_popup_discards_from_attached_set() -> None:
    """Closing a popup removes its page id from _popup_attached_pages."""
    tc = make_mock_tc()
    await add_mock_tab(tc)

    popup_page = make_mock_page()
    await tc._on_popup(popup_page)
    popup_id = tc.get_active_tab_id()

    assert id(popup_page) in tc._popup_attached_pages

    await tc.close_tab(popup_id)

    assert id(popup_page) not in tc._popup_attached_pages


@pytest.mark.asyncio
async def test_popup_inherits_parent_context_key() -> None:
    """Popup tab inherits context_key from parent tab."""
    tc = make_mock_tc()
    await add_mock_tab(tc, context_key="user-session-123")

    popup_page = make_mock_page()
    await tc._on_popup(popup_page)

    popup_handle = tc._tabs[tc.get_active_tab_id()]
    assert popup_handle.context_key == "user-session-123"


@pytest.mark.asyncio
async def test_popup_lru_eviction_when_max_tabs() -> None:
    """Popup triggers LRU eviction when MAX_TABS is reached."""
    tc = make_mock_tc()
    first_tab = await add_mock_tab(tc)

    for _ in range(9):
        await add_mock_tab(tc)

    assert len(tc._tabs) == 10

    popup_page = make_mock_page()
    await tc._on_popup(popup_page)

    assert len(tc._tabs) == 10
    assert first_tab not in tc._tabs


@pytest.mark.asyncio
async def test_on_popup_close_noop_for_unknown_tab() -> None:
    """_on_popup_close is a no-op for an already-removed tab."""
    tc = make_mock_tc()
    await add_mock_tab(tc)

    tc._on_popup_close("nonexistent_tab")

    assert len(tc._tabs) == 1


@pytest.mark.asyncio
async def test_recursive_popup_listener() -> None:
    """_on_popup attaches listener to the popup page itself for nested popups."""
    tc = make_mock_tc()
    await add_mock_tab(tc)

    popup_page = make_mock_page()
    await tc._on_popup(popup_page)

    assert id(popup_page) in tc._popup_attached_pages


@pytest.mark.asyncio
async def test_close_tab_popup_already_closed() -> None:
    """Closing a popup whose page is already closed skips page.close()."""
    tc = make_mock_tc()
    await add_mock_tab(tc)

    popup_page = make_mock_page()
    popup_page.is_closed = MagicMock(return_value=True)
    await tc._on_popup(popup_page)
    popup_id = tc.get_active_tab_id()

    await tc.close_tab(popup_id)

    popup_page.close.assert_not_awaited()


@pytest.mark.asyncio
async def test_close_tab_popup_close_exception() -> None:
    """Closing a popup handles page.close() exceptions gracefully."""
    tc = make_mock_tc()
    parent_id = await add_mock_tab(tc)

    popup_page = make_mock_page()
    popup_page.close = AsyncMock(side_effect=RuntimeError("Connection closed"))
    await tc._on_popup(popup_page)
    popup_id = tc.get_active_tab_id()

    await tc.close_tab(popup_id)

    assert popup_id not in tc._tabs
    assert tc.get_active_tab_id() == parent_id


@pytest.mark.asyncio
async def test_on_popup_no_active_tab() -> None:
    """_on_popup with no active tab sets parent_tab_id to None and context_key to empty."""
    tc = make_mock_tc()
    tc._active_tab_id = None

    popup_page = make_mock_page()
    await tc._on_popup(popup_page)

    popup_handle = tc._tabs[tc.get_active_tab_id()]
    assert popup_handle.is_popup is True
    assert popup_handle.parent_tab_id is None
    assert popup_handle.context_key == ""


@pytest.mark.asyncio
async def test_close_all_with_popup_tabs() -> None:
    """close_all correctly closes both normal and popup tabs."""
    tc = make_mock_tc()
    await add_mock_tab(tc)
    await add_mock_tab(tc)

    popup_page = make_mock_page()
    await tc._on_popup(popup_page)

    assert len(tc._tabs) == 3

    await tc.close_all()

    assert len(tc._tabs) == 0
    popup_page.close.assert_awaited_once()


@pytest.mark.asyncio
async def test_close_tab_popup_switches_to_parent() -> None:
    """close_tab (not _on_popup_close) also switches back to parent tab."""
    tc = make_mock_tc()
    parent_id = await add_mock_tab(tc)

    popup_page = make_mock_page()
    await tc._on_popup(popup_page)
    popup_id = tc.get_active_tab_id()

    assert tc.get_active_tab_id() == popup_id

    await tc.close_tab(popup_id)

    assert tc.get_active_tab_id() == parent_id


@pytest.mark.asyncio
async def test_on_popup_close_non_active_popup() -> None:
    """_on_popup_close for a non-active popup doesn't change active tab."""
    tc = make_mock_tc()
    parent_id = await add_mock_tab(tc)

    popup_page = make_mock_page()
    await tc._on_popup(popup_page)
    popup_id = tc.get_active_tab_id()

    await tc.switch_tab(parent_id)
    assert tc.get_active_tab_id() == parent_id

    tc._on_popup_close(popup_id)

    assert tc.get_active_tab_id() == parent_id
    assert popup_id not in tc._tabs


# =============================================================================
# Tab lookups that fail before the pool is touched
# =============================================================================


@pytest.mark.asyncio
async def test_close_tab_not_found() -> None:
    """Test closing non-existent tab raises ValueError."""
    tab_controller = make_mock_tc()
    with pytest.raises(ValueError, match="Tab not found: nonexistent"):
        await tab_controller.close_tab("nonexistent")


@pytest.mark.asyncio
async def test_switch_tab_not_found() -> None:
    """Test switching to non-existent tab raises ValueError."""
    tab_controller = make_mock_tc()
    with pytest.raises(ValueError, match="Tab not found: nonexistent"):
        await tab_controller.switch_tab("nonexistent")


@pytest.mark.asyncio
async def test_get_active_page_no_active_tab() -> None:
    """Test get_active_page raises RuntimeError when no active tab."""
    tab_controller = make_mock_tc()
    with pytest.raises(RuntimeError, match="No active tab"):
        tab_controller.get_active_page()


@pytest.mark.asyncio
async def test_get_active_tab_id_no_active_tab() -> None:
    """Test get_active_tab_id raises RuntimeError when no active tab."""
    tab_controller = make_mock_tc()
    with pytest.raises(RuntimeError, match="No active tab"):
        tab_controller.get_active_tab_id()
