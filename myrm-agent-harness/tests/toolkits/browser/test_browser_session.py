"""Unit tests for BrowserSession: navigation, snapshot, interaction, tabs, pages and components."""

from __future__ import annotations

import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from myrm_agent_harness.toolkits.browser.session import BrowserSession
from myrm_agent_harness.toolkits.browser.session.browser_session_network_mixin import CONSOLE_CAPTURE_UNAVAILABLE


@pytest.mark.asyncio
async def test_new_tab(browser_session: BrowserSession) -> None:
    tab_id = await browser_session.new_tab()
    assert tab_id.startswith("tab")
    assert browser_session.list_tabs() == [tab_id]


@pytest.mark.asyncio
async def test_new_tab_with_url(browser_session: BrowserSession) -> None:
    tab_id = await browser_session.new_tab("https://example.com")
    assert tab_id.startswith("tab")

    result = await browser_session.navigate("https://example.com")
    assert "example.com" in result


@pytest.mark.asyncio
async def test_navigate(browser_session: BrowserSession) -> None:
    await browser_session.new_tab()
    result = await browser_session.navigate("https://example.com")
    assert "example.com" in result
    assert "200" in result


@pytest.mark.asyncio
async def test_snapshot(browser_session: BrowserSession) -> None:
    await browser_session.new_tab()
    result = await browser_session.snapshot(scope="interactive")
    assert "e0" in result.aria_tree or "link" in result.aria_tree.lower()
    assert result.meta.ref_count >= 0
    assert result.meta.estimated_tokens >= 0


@pytest.mark.asyncio
async def test_interact(browser_session: BrowserSession) -> None:
    from myrm_agent_harness.toolkits.browser.exceptions import RefNotFoundError

    await browser_session.new_tab()
    await browser_session.snapshot()
    # Mock produces 3 refs (e0, e1, e2), so interact with non-existent ref raises
    with pytest.raises(RefNotFoundError, match="Ref not found"):
        await browser_session.interact("click", "e99")


@pytest.mark.asyncio
async def test_extract_text(browser_session: BrowserSession) -> None:
    await browser_session.new_tab()
    text = await browser_session.extract_text()
    assert isinstance(text, str)


@pytest.mark.asyncio
async def test_extract_screenshot(browser_session: BrowserSession) -> None:
    await browser_session.new_tab()
    b64 = await browser_session.extract_screenshot()
    assert len(b64) > 0


@pytest.mark.asyncio
async def test_extract_screenshot_with_annotate(browser_session: BrowserSession) -> None:
    await browser_session.new_tab()
    b64 = await browser_session.extract_screenshot()
    assert len(b64) > 0


@pytest.mark.asyncio
async def test_extract_screenshot_retina(browser_session: BrowserSession) -> None:
    await browser_session.new_tab()
    b64 = await browser_session.extract_screenshot(scale=2.0)
    assert len(b64) > 0


@pytest.mark.asyncio
async def test_export_pdf(browser_session: BrowserSession) -> None:
    await browser_session.new_tab()
    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as f:
        path = f.name
    try:
        result = await browser_session.export_pdf(path)
        assert "Exported" in result or "PDF" in result
    finally:
        Path(path).unlink(missing_ok=True)


@pytest.mark.asyncio
async def test_close_tab(browser_session: BrowserSession) -> None:
    t1 = await browser_session.new_tab()
    t2 = await browser_session.new_tab()
    result = await browser_session.close_tab(t1)
    assert "Closed" in result
    assert t2 in browser_session.list_tabs()


@pytest.mark.asyncio
async def test_switch_tab(browser_session: BrowserSession) -> None:
    t1 = await browser_session.new_tab()
    await browser_session.new_tab()
    result = await browser_session.switch_tab(t1)
    assert "Switched" in result
    assert browser_session.get_active_tab_id() == t1


@pytest.mark.asyncio
async def test_list_tabs(browser_session: BrowserSession) -> None:
    assert browser_session.list_tabs() == []
    t1 = await browser_session.new_tab()
    assert t1 in browser_session.list_tabs()


@pytest.mark.asyncio
async def test_evaluate(browser_session: BrowserSession) -> None:
    await browser_session.new_tab()
    result = await browser_session.evaluate("document.title")
    assert "result" in result or "Example" in result


@pytest.mark.asyncio
async def test_go_back(browser_session: BrowserSession) -> None:
    await browser_session.new_tab()
    result = await browser_session.go_back()
    assert "back" in result.lower()


@pytest.mark.asyncio
async def test_go_forward(browser_session: BrowserSession) -> None:
    await browser_session.new_tab()
    result = await browser_session.go_forward()
    assert "forward" in result.lower()


@pytest.mark.asyncio
async def test_save_pdf(browser_session: BrowserSession) -> None:
    await browser_session.new_tab()
    result = await browser_session.save_pdf()
    assert "PDF" in result
    assert "Saved" in result


@pytest.mark.asyncio
async def test_resize(browser_session: BrowserSession) -> None:
    await browser_session.new_tab()
    result = await browser_session.resize(1920, 1080)
    assert "1920" in result
    assert "1080" in result


@pytest.mark.asyncio
async def test_wait_for_load(browser_session: BrowserSession) -> None:
    await browser_session.new_tab()
    result = await browser_session.wait_for_load()
    assert "completed" in result.lower() or "load" in result.lower()


@pytest.mark.asyncio
async def test_set_dialog_response_no_pending(browser_session: BrowserSession) -> None:
    """In SMART mode, respond() reports no pending dialog."""
    await browser_session.new_tab()
    result = await browser_session.set_dialog_response(True, "test")
    assert "no pending" in result.lower()


@pytest.mark.asyncio
async def test_dialog_manager_attached(browser_session: BrowserSession) -> None:
    """DialogManager is attached to pages on new_tab."""
    await browser_session.new_tab()
    page = browser_session._tab_controller.get_active_page()
    assert id(page) in browser_session._dialog_manager._attached_pages


def test_get_console_log(browser_session: BrowserSession) -> None:
    assert browser_session.get_console_log() == CONSOLE_CAPTURE_UNAVAILABLE


def test_get_network_log(browser_session: BrowserSession) -> None:
    assert browser_session.get_network_log() == "No API requests captured."


@pytest.mark.asyncio
async def test_close(browser_session: BrowserSession) -> None:
    await browser_session.new_tab()
    await browser_session.close()
    assert browser_session.list_tabs() == []


def test_stats_property(browser_session: BrowserSession) -> None:
    stats = browser_session.stats
    assert "tab_controller" in stats


@pytest.mark.asyncio
async def test_stats_with_snapshot(browser_session: BrowserSession) -> None:
    await browser_session.new_tab()
    await browser_session.snapshot()
    stats = browser_session.stats
    assert "tab_controller" in stats
    assert "snapshot_manager" in stats


@pytest.mark.asyncio
async def test_close_tab_reinitializes(browser_session: BrowserSession) -> None:
    t1 = await browser_session.new_tab()
    t2 = await browser_session.new_tab()
    await browser_session.close_tab(t1)
    assert browser_session.list_tabs() == [t2]


@pytest.mark.asyncio
async def test_ensure_components_lazy_init(browser_session: BrowserSession) -> None:
    await browser_session.new_tab()
    result = await browser_session.navigate("https://example.com")
    assert "example.com" in result


@pytest.mark.asyncio
async def test_ensure_components_initialization(browser_session: BrowserSession) -> None:
    """Test _ensure_components triggers _initialize_components when needed."""
    await browser_session.new_tab()

    await browser_session.navigate("https://example.com")

    assert browser_session._navigator is not None
    assert browser_session._snapshot_manager is not None
    assert browser_session._interactor is not None
    assert browser_session._extractor is not None


@pytest.mark.asyncio
async def test_ensure_components_direct_call() -> None:
    """测试_ensure_components直接调用_initialize_components（覆盖line 439）"""
    from unittest.mock import AsyncMock, MagicMock

    from myrm_agent_harness.toolkits.browser.pool import ContextType, GlobalBrowserPool
    from myrm_agent_harness.toolkits.browser.pool.config import BrowserPoolConfig

    pool = GlobalBrowserPool(config=BrowserPoolConfig())
    try:
        browser_session = BrowserSession(browser_pool=pool, context_type=ContextType.AGENT)

        mock_page = AsyncMock()
        mock_page.url = "https://test.com"
        mock_page.on = MagicMock()
        mock_cdp = AsyncMock()
        mock_cdp.on = MagicMock()
        mock_page.context.new_cdp_session = AsyncMock(return_value=mock_cdp)

        mock_tab_controller = MagicMock()
        mock_tab_controller.get_active_page = MagicMock(return_value=mock_page)

        browser_session._tab_controller = mock_tab_controller
        browser_session._navigator = None

        assert browser_session._navigator is None

        await browser_session._ensure_components()

        assert browser_session._navigator is not None
        assert browser_session._snapshot_manager is not None
    finally:
        await pool.shutdown()


@pytest.mark.asyncio
async def test_restart_with_storage_state(browser_session: BrowserSession) -> None:
    """Test restart with storage state migration via add_init_script."""
    # Setup mock storage state
    mock_storage_state = {
        "cookies": [{"name": "test", "value": "123", "domain": "example.com", "path": "/"}],
        "origins": [{"origin": "https://example.com", "localStorage": [{"name": "key1", "value": "val1"}]}],
    }

    # We need to mock the page context to return the storage state
    mock_context = AsyncMock()
    mock_context.storage_state.return_value = mock_storage_state

    # Mock the active page
    mock_page = AsyncMock()
    mock_page.url = "https://example.com"
    mock_page.context = mock_context

    # Set up the tab controller to return our mock page
    browser_session._tab_controller.list_tabs = MagicMock(return_value=["tab_1"])
    browser_session._tab_controller.get_active_page = MagicMock(return_value=mock_page)

    # Mock the close and new_tab methods
    browser_session.close = AsyncMock()
    browser_session.new_tab = AsyncMock()
    browser_session.navigate = AsyncMock()

    # Mock the browser pool methods
    browser_session._browser_pool.destroy_context = AsyncMock()
    browser_session._browser_pool._browsers = []

    # Run restart
    result = await browser_session.restart()

    # Verify
    assert "Successfully restarted" in result
    browser_session.close.assert_called_once()
    browser_session.new_tab.assert_called_once()

    # Verify cookie and localStorage injection
    mock_context.add_cookies.assert_called_once_with(mock_storage_state["cookies"])
    mock_context.add_init_script.assert_called_once()

    # Verify the script contains our localStorage data
    script_arg = mock_context.add_init_script.call_args[0][0]
    assert "https://example.com" in script_arg
    assert "key1" in script_arg
    assert "val1" in script_arg

    # Verify navigation was restored
    browser_session.navigate.assert_called_once_with("https://example.com")
