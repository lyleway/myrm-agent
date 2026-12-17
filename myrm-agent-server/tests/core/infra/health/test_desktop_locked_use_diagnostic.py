"""Tests for DesktopLockedUseDiagnostic."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from app.core.infra.health.desktop_locked_use_diagnostic import DesktopLockedUseDiagnostic
from app.services.locked_use.curtain_bridge import CurtainBridgeState


@pytest.mark.asyncio
@pytest.mark.parametrize("system", ["Linux", "Windows"])
async def test_non_macos_reports_pass_na(system: str) -> None:
    with patch("app.core.infra.health.desktop_locked_use_diagnostic.platform.system", return_value=system):
        report = await DesktopLockedUseDiagnostic().check_health()
    assert report.status == "pass"
    assert report.code == "OK_DESKTOP_LOCKED_USE_N_A"
    # The privacy curtain runs on Windows too, so the not-applicable copy must say where each feature is available.
    assert "Windows" in report.message
    assert "macOS" in report.message


@pytest.mark.asyncio
async def test_missing_bridge_warns() -> None:
    with (
        patch("app.core.infra.health.desktop_locked_use_diagnostic.platform.system", return_value="Darwin"),
        patch(
            "app.services.locked_use.curtain_bridge.curtain_state_path",
            return_value=None,
        ),
    ):
        report = await DesktopLockedUseDiagnostic().check_health()
    assert report.status == "warn"
    assert report.code == "WARN_CURTAIN_BRIDGE_MISSING"


@pytest.mark.asyncio
async def test_locked_use_without_shell_fails() -> None:
    path = MagicMock()
    path.name = "curtain_state.json"
    state = CurtainBridgeState(
        active=False,
        pending_auto_unlock=False,
        last_physical_input_ms=0,
        shell_alive=False,
    )
    with (
        patch("app.core.infra.health.desktop_locked_use_diagnostic.platform.system", return_value="Darwin"),
        patch("app.services.locked_use.curtain_bridge.curtain_state_path", return_value=path),
        patch("app.services.locked_use.curtain_bridge.read_curtain_state", return_value=state),
        patch("app.services.locked_use.curtain_bridge.shell_alive", return_value=False),
        patch("app.services.locked_use.curtain_bridge.locked_use_enabled", return_value=True),
    ):
        report = await DesktopLockedUseDiagnostic().check_health()
    assert report.status == "fail"
    assert report.code == "ERR_DESKTOP_SHELL_UNAVAILABLE"


@pytest.mark.asyncio
async def test_authorized_unreadable_bridge_reports_shell_unavailable() -> None:
    """已授权且状态读不出：与壳不可达同一问题码，不得报通过。"""
    path = MagicMock()
    path.name = "curtain_state.json"
    with (
        patch("app.core.infra.health.desktop_locked_use_diagnostic.platform.system", return_value="Darwin"),
        patch("app.services.locked_use.curtain_bridge.curtain_state_path", return_value=path),
        patch("app.services.locked_use.curtain_bridge.read_curtain_state", return_value=None),
        patch("app.services.locked_use.curtain_bridge.shell_alive", return_value=True),
        patch("app.services.locked_use.curtain_bridge.locked_use_enabled", return_value=True),
    ):
        report = await DesktopLockedUseDiagnostic().check_health()
    assert report.status == "fail"
    assert report.code == "ERR_DESKTOP_SHELL_UNAVAILABLE"
    assert report.detail is not None
    assert "unreadable" in report.detail


@pytest.mark.asyncio
async def test_held_lease_without_a_shell_fails_even_when_unauthorized() -> None:
    """租约位置位而壳已消失：回锁可能延迟，与是否授权无关，必须报出来。"""
    path = MagicMock()
    path.name = "curtain_state.json"
    state = CurtainBridgeState(
        active=True,
        pending_auto_unlock=True,
        last_physical_input_ms=0,
        shell_alive=False,
    )
    with (
        patch("app.core.infra.health.desktop_locked_use_diagnostic.platform.system", return_value="Darwin"),
        patch("app.services.locked_use.curtain_bridge.curtain_state_path", return_value=path),
        patch("app.services.locked_use.curtain_bridge.read_curtain_state", return_value=state),
        patch("app.services.locked_use.curtain_bridge.shell_alive", return_value=False),
        patch("app.services.locked_use.curtain_bridge.locked_use_enabled", return_value=False),
    ):
        report = await DesktopLockedUseDiagnostic().check_health()
    assert report.status == "fail"
    assert report.code == "ERR_DESKTOP_SHELL_UNAVAILABLE"
    assert report.detail is not None
    assert "unlock lease is held" in report.detail
    assert "Locked Use is enabled" not in report.detail


@pytest.mark.asyncio
async def test_authorized_reachable_bridge_passes_and_says_so() -> None:
    path = MagicMock()
    path.name = "curtain_state.json"
    state = CurtainBridgeState(
        active=False,
        pending_auto_unlock=False,
        last_physical_input_ms=0,
        shell_alive=True,
    )
    with (
        patch("app.core.infra.health.desktop_locked_use_diagnostic.platform.system", return_value="Darwin"),
        patch("app.services.locked_use.curtain_bridge.curtain_state_path", return_value=path),
        patch("app.services.locked_use.curtain_bridge.read_curtain_state", return_value=state),
        patch("app.services.locked_use.curtain_bridge.shell_alive", return_value=True),
        patch("app.services.locked_use.curtain_bridge.locked_use_enabled", return_value=True),
    ):
        report = await DesktopLockedUseDiagnostic().check_health()
    assert report.status == "pass"
    assert report.code == "OK_DESKTOP_LOCKED_USE_READY"
    assert report.detail is not None
    assert report.detail.endswith("Locked Use enabled.")


@pytest.mark.asyncio
async def test_unauthorized_unreadable_bridge_still_passes() -> None:
    """未授权且状态读不出：桥已配置、壳仍在 → 通过（不把读不出升成失败）。"""
    path = MagicMock()
    path.name = "curtain_state.json"
    with (
        patch("app.core.infra.health.desktop_locked_use_diagnostic.platform.system", return_value="Darwin"),
        patch("app.services.locked_use.curtain_bridge.curtain_state_path", return_value=path),
        patch("app.services.locked_use.curtain_bridge.read_curtain_state", return_value=None),
        patch("app.services.locked_use.curtain_bridge.shell_alive", return_value=True),
        patch("app.services.locked_use.curtain_bridge.locked_use_enabled", return_value=False),
    ):
        report = await DesktopLockedUseDiagnostic().check_health()
    assert report.status == "pass"
    assert report.code == "OK_DESKTOP_LOCKED_USE_READY"
