"""Tests for navigate blocklist enforcement and compact interactive summary."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from myrm_agent_harness.toolkits.browser.domain_filter import DomainAllowlist
from myrm_agent_harness.toolkits.browser.pool.extension_bridge import (
    ExtensionBridgeNotAvailableError,
    ExtensionTab,
)
from myrm_agent_harness.toolkits.browser.session.browser_session_navigation_mixin import (
    _NAVIGATE_INTERACTIVE_SUMMARY_MAX_LINES,
    BrowserSessionNavigationMixin,
)
from myrm_agent_harness.utils.errors import ToolError


class _NavigationProbe(BrowserSessionNavigationMixin):
    def __init__(self, blocklist: DomainAllowlist | None = None) -> None:
        self._domain_blocklist = blocklist
        self.snapshot = AsyncMock()
        self._ensure_not_user_takeover = AsyncMock()


class _ExtensionNavigationProbe(BrowserSessionNavigationMixin):
    def __init__(self, bridge: MagicMock) -> None:
        self._extension_bridge = bridge


def test_hostname_blocked_by_policy_matches_blocklist() -> None:
    probe = _NavigationProbe(DomainAllowlist.from_strings(["facebook.com"]))
    blocked = probe._hostname_blocked_by_policy("https://facebook.com/login")
    assert blocked == "facebook.com"


def test_hostname_blocked_by_policy_empty_blocklist() -> None:
    probe = _NavigationProbe(DomainAllowlist.from_strings([]))
    assert probe._hostname_blocked_by_policy("https://example.com") is None


def test_hostname_blocked_by_policy_lets_other_hosts_pass() -> None:
    probe = _NavigationProbe(DomainAllowlist.from_strings(["facebook.com"]))
    assert probe._hostname_blocked_by_policy("https://example.com/login") is None


@pytest.mark.asyncio
async def test_append_navigate_interactive_summary_caps_lines() -> None:
    probe = _NavigationProbe()
    total_lines = _NAVIGATE_INTERACTIVE_SUMMARY_MAX_LINES + 20
    lines = [f'- button "B{i}" [ref=e{i}]' for i in range(total_lines)]
    snap = MagicMock()
    snap.aria_tree = "\n".join(lines)
    probe.snapshot = AsyncMock(return_value=snap)

    result = await probe._append_navigate_interactive_summary("Navigated OK")

    assert "Navigated OK" in result
    assert "Interactive refs:" in result
    excess = total_lines - _NAVIGATE_INTERACTIVE_SUMMARY_MAX_LINES
    assert f"{excess} more refs" in result


@pytest.mark.asyncio
async def test_append_navigate_interactive_summary_without_a_ref_adds_nothing() -> None:
    probe = _NavigationProbe()
    snap = MagicMock()
    snap.aria_tree = '- heading "Title" [level=1]\n- text: no controls here'
    probe.snapshot = AsyncMock(return_value=snap)

    assert await probe._append_navigate_interactive_summary("Navigated OK") == "Navigated OK"


@pytest.mark.asyncio
async def test_append_navigate_interactive_summary_snapshot_failure_returns_base() -> None:
    probe = _NavigationProbe()
    probe.snapshot = AsyncMock(side_effect=RuntimeError("snapshot failed"))

    result = await probe._append_navigate_interactive_summary("Navigated OK")

    assert result == "Navigated OK"


@pytest.mark.asyncio
async def test_navigate_raises_when_domain_blocked() -> None:
    probe = _NavigationProbe(DomainAllowlist.from_strings(["evil.com"]))
    probe._ensure_components = AsyncMock()
    tab_ctrl = MagicMock()
    tab_ctrl.list_tabs.return_value = ["existing-tab"]
    probe._tab_controller = tab_ctrl
    probe._terminal_challenges = {}

    with pytest.raises(ToolError) as exc_info:
        await probe.navigate("https://evil.com/page")

    assert exc_info.value.error_code == "BROWSER_URL_BLOCKLIST"
    probe._ensure_components.assert_awaited_once()


@pytest.mark.asyncio
async def test_navigate_via_extension_prefers_navigate_url_path() -> None:
    bridge = MagicMock()
    bridge.is_connected.return_value = True
    bridge.navigate_to_url = AsyncMock(
        return_value=ExtensionTab(
            tab_id=11,
            url="http://portal.corp.local/dashboard",
            title="Dashboard",
            domain="portal.corp.local",
            active=False,
        )
    )

    probe = _ExtensionNavigationProbe(bridge)
    result = await probe._navigate_via_extension("http://portal.corp.local/dashboard")

    assert "via extension bridge — private network" in result
    bridge.navigate_to_url.assert_awaited_once()


@pytest.mark.asyncio
async def test_navigate_via_extension_unknown_action_requires_extension_upgrade() -> None:
    bridge = MagicMock()
    bridge.is_connected.return_value = True
    bridge.navigate_to_url = AsyncMock(side_effect=ExtensionBridgeNotAvailableError("Unknown action: navigate_url"))

    probe = _ExtensionNavigationProbe(bridge)
    with pytest.raises(ToolError) as exc_info:
        await probe._navigate_via_extension("http://portal.corp.local/health")

    assert exc_info.value.error_code == "PRIVATE_URL_EXTENSION_UPGRADE_REQUIRED"


@pytest.mark.asyncio
async def test_navigate_via_extension_maps_disconnected_to_extension_lost() -> None:
    bridge = MagicMock()
    bridge.is_connected.return_value = True
    bridge.navigate_to_url = AsyncMock(
        side_effect=ExtensionBridgeNotAvailableError("Browser extension is not connected")
    )

    probe = _ExtensionNavigationProbe(bridge)
    with pytest.raises(ToolError) as exc_info:
        await probe._navigate_via_extension("http://portal.corp.local/health")

    assert exc_info.value.error_code == "PRIVATE_URL_EXTENSION_LOST"


@pytest.mark.asyncio
async def test_navigate_via_extension_refuses_when_the_extension_is_not_connected() -> None:
    bridge = MagicMock()
    bridge.is_connected.return_value = False
    bridge.navigate_to_url = AsyncMock()

    probe = _ExtensionNavigationProbe(bridge)
    with pytest.raises(ToolError) as exc_info:
        await probe._navigate_via_extension("http://portal.corp.local/health")

    assert exc_info.value.error_code == "PRIVATE_URL_NO_EXTENSION"
    bridge.navigate_to_url.assert_not_awaited()


@pytest.mark.asyncio
async def test_navigate_via_extension_reports_any_other_failure_with_its_cause() -> None:
    failure = ExtensionBridgeNotAvailableError("tab limit reached")
    bridge = MagicMock()
    bridge.is_connected.return_value = True
    bridge.navigate_to_url = AsyncMock(side_effect=failure)

    probe = _ExtensionNavigationProbe(bridge)
    with pytest.raises(ToolError, match="tab limit reached") as exc_info:
        await probe._navigate_via_extension("http://portal.corp.local/health")

    assert exc_info.value.error_code == "PRIVATE_URL_NAV_FAILED"
    assert exc_info.value.__cause__ is failure
