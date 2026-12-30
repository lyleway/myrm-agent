"""Unit tests for BrowserSession's saved-session API (save, restore, list, delete) with and without a vault."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from myrm_agent_harness.toolkits.browser.session import BrowserSession


@pytest.mark.asyncio
async def test_save_session(browser_session_with_vault: BrowserSession) -> None:
    await browser_session_with_vault.new_tab("https://example.com/")
    page = browser_session_with_vault._tab_controller.get_active_page()
    page.context.storage_state = AsyncMock(
        return_value={"cookies": [{"name": "sid", "value": "a", "domain": "example.com", "path": "/"}], "origins": []}
    )
    result = await browser_session_with_vault.save_session("example.com")
    assert "Saved" in result
    assert "example.com" in result


@pytest.mark.asyncio
async def test_save_session_with_nothing_to_save_is_an_error(
    browser_session_with_vault: BrowserSession, mock_session_vault: MagicMock
) -> None:
    """A page that holds no state for the domain must not be reported as a saved login."""
    await browser_session_with_vault.new_tab("https://example.com/")
    result = await browser_session_with_vault.save_session("example.com")
    assert result.startswith("Error:")
    mock_session_vault.save.assert_not_called()


@pytest.mark.asyncio
async def test_save_session_refuses_a_page_outside_the_domain(
    browser_session_with_vault: BrowserSession, mock_session_vault: MagicMock
) -> None:
    """A login is bound to the page it was saved from, so a page of another site cannot save the domain."""
    await browser_session_with_vault.new_tab("https://other.test/")
    result = await browser_session_with_vault.save_session("example.com")
    assert result.startswith("Error:")
    mock_session_vault.save.assert_not_called()


@pytest.mark.asyncio
async def test_save_session_refuses_a_blank_page(
    browser_session_with_vault: BrowserSession, mock_session_vault: MagicMock
) -> None:
    await browser_session_with_vault.new_tab()
    result = await browser_session_with_vault.save_session("example.com")
    assert result.startswith("Error:")
    assert "no web address" in result
    mock_session_vault.save.assert_not_called()


@pytest.mark.asyncio
async def test_restore_session_no_saved(browser_session_with_vault: BrowserSession) -> None:
    await browser_session_with_vault.new_tab()
    result = await browser_session_with_vault.restore_session("nonexistent.com")
    assert "No saved session" in result


@pytest.mark.asyncio
async def test_restore_session(browser_session_with_vault: BrowserSession, mock_session_vault: MagicMock) -> None:
    from dataclasses import dataclass

    @dataclass
    class MockSessionEntry:
        storage_state: dict
        origin: str | None = None

    await browser_session_with_vault.new_tab()

    # Mock vault to return a saved session
    mock_session_vault.load = AsyncMock(return_value=MockSessionEntry(storage_state={"cookies": [], "origins": []}))

    result = await browser_session_with_vault.restore_session("restore-test.com")
    assert "Restored" in result


@pytest.mark.asyncio
async def test_list_sessions_empty(browser_session_with_vault: BrowserSession) -> None:
    result = await browser_session_with_vault.list_sessions()
    assert "No saved sessions" in result or "sessions" in result.lower()


@pytest.mark.asyncio
async def test_list_sessions_with_data(
    browser_session_with_vault: BrowserSession, mock_session_vault: MagicMock
) -> None:
    await browser_session_with_vault.new_tab()

    # Mock vault to return a list with one domain
    mock_session_vault.list_domains = AsyncMock(return_value=["list-test.com"])

    result = await browser_session_with_vault.list_sessions()
    assert "list-test.com" in result


@pytest.mark.asyncio
async def test_delete_session_no_saved(
    browser_session_with_vault: BrowserSession, mock_session_vault: MagicMock
) -> None:
    # Mock vault to return False (not found)
    mock_session_vault.delete = AsyncMock(return_value=False)

    result = await browser_session_with_vault.delete_session("nonexistent.com")
    assert "No saved session" in result


@pytest.mark.asyncio
async def test_delete_session(browser_session_with_vault: BrowserSession, mock_session_vault: MagicMock) -> None:
    await browser_session_with_vault.new_tab()

    # Mock vault to return True (deleted successfully)
    mock_session_vault.delete = AsyncMock(return_value=True)

    result = await browser_session_with_vault.delete_session("delete-test.com")
    assert "Deleted" in result


@pytest.mark.asyncio
async def test_save_session_no_vault(browser_session: BrowserSession) -> None:
    """Test save_session returns error when vault not configured."""
    await browser_session.new_tab()
    result = await browser_session.save_session("test.com")
    assert "Error" in result
    assert "not configured" in result


@pytest.mark.asyncio
async def test_restore_session_no_vault(browser_session: BrowserSession) -> None:
    """Test restore_session returns error when vault not configured."""
    await browser_session.new_tab()
    result = await browser_session.restore_session("test.com")
    assert "Error" in result
    assert "not configured" in result


@pytest.mark.asyncio
async def test_list_sessions_no_vault(browser_session: BrowserSession) -> None:
    """Test list_sessions returns error when vault not configured."""
    result = await browser_session.list_sessions()
    assert "Error" in result
    assert "not configured" in result


@pytest.mark.asyncio
async def test_delete_session_no_vault(browser_session: BrowserSession) -> None:
    """Test delete_session returns error when vault not configured."""
    result = await browser_session.delete_session("test.com")
    assert "Error" in result
    assert "not configured" in result
