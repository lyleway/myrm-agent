"""Unit tests for navigation interactive summary and extraction vault spill thresholds.

Strictly unit level: mocks BrowserSession components to verify adaptive limits
and vault overflow behaviors without launching real browsers.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from myrm_agent_harness.toolkits.browser.session.browser_session_extraction_mixin import (
    _DEFAULT_VAULT_SPILL_CHAR_THRESHOLD,
    BrowserSessionExtractionMixin,
)
from myrm_agent_harness.toolkits.browser.session.browser_session_navigation_mixin import (
    _NAVIGATE_INTERACTIVE_SUMMARY_MAX_CHARS,
    _NAVIGATE_INTERACTIVE_SUMMARY_MAX_LINES,
    BrowserSessionNavigationMixin,
)
from myrm_agent_harness.toolkits.browser.session.snapshot_result import SnapshotResult


class _DummyNavSession(BrowserSessionNavigationMixin):
    def __init__(self, aria_tree: str):
        self._aria_tree = aria_tree
        self.snapshot_calls = []

    async def snapshot(self, **kwargs) -> SnapshotResult:
        self.snapshot_calls.append(kwargs)
        from types import MappingProxyType

        from myrm_agent_harness.toolkits.browser.snapshot import SnapshotMeta

        return SnapshotResult(
            aria_tree=self._aria_tree,
            refs=MappingProxyType({}),
            meta=SnapshotMeta(ref_count=0, estimated_tokens=10),
            is_incremental=False,
        )


class _DummyExtractSession(BrowserSessionExtractionMixin):
    def __init__(self, full_text: str, vault_mock=None):
        self._ensure_components = AsyncMock()
        self._extractor = MagicMock()
        self._extractor.extract_full_text = AsyncMock(return_value=full_text)
        self._tab_controller = MagicMock()
        self._tab_controller.get_active_tab_id.return_value = "tab-1"
        self._tab_controller.get_text_snapshot.return_value = None
        active_page = MagicMock()
        active_page.url = "https://example.com/long-page"
        self._tab_controller.get_active_page.return_value = active_page
        self._vision_llm = None
        self._content_vault = vault_mock

    def _require_extractor(self):
        return self._extractor


@pytest.mark.asyncio
async def test_navigation_interactive_summary_keeps_ref_lines_within_the_caps():
    """Only lines with a ref are listed (no token budget on the tree), capped by line count and by characters."""
    assert _NAVIGATE_INTERACTIVE_SUMMARY_MAX_CHARS == 6000
    assert _NAVIGATE_INTERACTIVE_SUMMARY_MAX_LINES == 100

    # 120 interactive lines, each followed by a line without a ref (a heading, a property line)
    many_lines = "\n".join(f'  - button "Button {i}" [ref=e{i}]:\n    - /url: /page/{i}' for i in range(120))
    session = _DummyNavSession(many_lines)

    res = await session._append_navigate_interactive_summary("Navigated to https://example.com")

    assert session.snapshot_calls == [
        {"scope": "interactive", "compact": True, "diff": False, "update_baseline": False}
    ]
    assert '\n- button "Button 0" [ref=e0]\n' in res
    assert '\n- button "Button 99" [ref=e99]\n' in res
    assert "Button 100" not in res
    assert "/url:" not in res
    assert "... (20 more refs; use browser_snapshot for full tree)" in res


@pytest.mark.asyncio
async def test_navigation_interactive_summary_stops_at_the_character_cap():
    """Long lines reach the character cap before the line cap."""
    long_name = "x" * 400
    lines = "\n".join(f'- link "{long_name}{i}" [ref=e{i}]' for i in range(50))
    session = _DummyNavSession(lines)

    res = await session._append_navigate_interactive_summary("Navigated")

    listed = [line for line in res.splitlines() if "[ref=e" in line]
    assert 0 < len(listed) < 50
    assert sum(len(line) + 1 for line in listed) <= _NAVIGATE_INTERACTIVE_SUMMARY_MAX_CHARS
    assert f"{50 - len(listed)} more refs" in res


@pytest.mark.asyncio
async def test_extraction_vault_spill_threshold():
    """Verify content > 30000 chars is offloaded to ContentVault."""
    assert _DEFAULT_VAULT_SPILL_CHAR_THRESHOLD == 30000

    vault = MagicMock()
    vault.put.return_value = "vault://session-123/extracted.md"

    # 35,000 chars (over threshold)
    large_text = "A" * 35000
    session = _DummyExtractSession(large_text, vault_mock=vault)

    result = await session.extract_text(resume_cursor=0, max_length=20000)

    # ContentVault must be called
    vault.put.assert_called_once()
    assert "Vault URI: vault://session-123/extracted.md" in result
    assert "Page content is extremely long (35000 chars)" in result


@pytest.mark.asyncio
async def test_extraction_under_threshold_no_vault():
    """Verify content under threshold does standard pagination without vault."""
    vault = MagicMock()

    # 25,000 chars (under 30,000 threshold but over max_length 20,000)
    medium_text = "B" * 25000
    session = _DummyExtractSession(medium_text, vault_mock=vault)

    result = await session.extract_text(resume_cursor=0, max_length=20000)

    # Vault not triggered
    vault.put.assert_not_called()
    assert "Vault URI" not in result
    assert "5000 chars remaining" in result
