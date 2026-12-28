"""WindowsBackend paths that reach the OS only through ctypes, mss, pyautogui or the screen detector.

Every platform shim is replaced per test, so each branch runs on any host and nothing touches a real
display. The shared-fixture suite for click/type/scroll lives in ``test_windows_backend.py``.
"""

from __future__ import annotations

import ctypes
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from myrm_agent_harness.toolkits.computer_use.backends.windows import backend as win_backend
from myrm_agent_harness.toolkits.computer_use.keys import KeyCombo
from myrm_agent_harness.toolkits.computer_use.screen_detector import ScreenDetector
from myrm_agent_harness.toolkits.computer_use.types import ScreenLockState

_DETECTOR_ACCESSOR = "myrm_agent_harness.toolkits.computer_use.screen_detector.get_default_screen_detector"
_PNG_LOOKS_CAPTURABLE = "myrm_agent_harness.toolkits.computer_use.capture_probe.png_bytes_look_capturable"
_PRIMARY_MONITOR_PNG = b"primary-monitor-png"


@contextmanager
def _fake_mss(monitors: list[dict[str, int]]) -> Iterator[MagicMock]:
    """Install ``mss`` / ``mss.tools`` doubles; yields the screenshot session they hand out."""
    session = MagicMock()
    session.monitors = monitors
    session.grab.return_value = SimpleNamespace(rgb=b"rgb", size=(2, 2))
    factory = MagicMock()
    factory.mss.return_value.__enter__.return_value = session
    factory.tools.to_png.return_value = _PRIMARY_MONITOR_PNG
    with patch.dict(sys.modules, {"mss": factory, "mss.tools": factory.tools}):
        yield session


def _detector_in(state: ScreenLockState) -> ScreenDetector:
    detector = ScreenDetector()
    detector.set_override_state(state)
    return detector


def _windll(**dlls: MagicMock) -> SimpleNamespace:
    return SimpleNamespace(**dlls)


class TestScreenStateReading:
    """The backend answers the safety gate from the shared detector, never from its own probe."""

    @pytest.mark.parametrize(
        ("state", "locked"),
        [
            (ScreenLockState.LOCKED, True),
            (ScreenLockState.UNKNOWN, True),
            (ScreenLockState.SLEEPING, False),
            (ScreenLockState.UNLOCKED, False),
        ],
    )
    def test_lock_reading_refuses_locked_or_unreadable_but_not_sleep(
        self, state: ScreenLockState, locked: bool
    ) -> None:
        with patch(_DETECTOR_ACCESSOR, return_value=_detector_in(state)):
            assert win_backend.WindowsBackend().is_screen_locked() is locked

    @pytest.mark.parametrize(
        ("state", "asleep"),
        [
            (ScreenLockState.SLEEPING, True),
            (ScreenLockState.LOCKED, False),
            (ScreenLockState.UNKNOWN, False),
            (ScreenLockState.UNLOCKED, False),
        ],
    )
    def test_display_asleep_only_for_the_sleeping_state(self, state: ScreenLockState, asleep: bool) -> None:
        with patch(_DETECTOR_ACCESSOR, return_value=_detector_in(state)):
            assert win_backend.WindowsBackend().is_display_asleep() is asleep


class TestScreenshot:
    @pytest.mark.asyncio
    async def test_window_targeted_capture_is_refused(self) -> None:
        with pytest.raises(RuntimeError, match="window-targeted capture is not supported"):
            await win_backend.WindowsBackend().screenshot(app_name="Notepad")

    @pytest.mark.asyncio
    async def test_primary_monitor_is_captured_through_mss_when_nothing_is_excluded(self) -> None:
        with (
            patch.object(win_backend, "_capture_screen_excluding_titles", return_value=None) as excluding,
            _fake_mss([{}, {"left": 0}]) as session,
        ):
            png = await win_backend.WindowsBackend().screenshot()
        assert png == _PRIMARY_MONITOR_PNG
        session.grab.assert_called_once_with({"left": 0})
        # The overlay title is always masked, so the exclusion capture is always attempted first.
        excluding.assert_called_once_with(frozenset({"Visual Approval Overlay"}))

    @pytest.mark.asyncio
    async def test_exclusion_capture_wins_over_mss_and_includes_injected_titles(self) -> None:
        backend = win_backend.WindowsBackend()
        backend.set_excluded_capture_window_titles(["Privacy Curtain"])
        with (
            patch.object(win_backend, "_capture_screen_excluding_titles", return_value=b"masked-png") as excluding,
            _fake_mss([{}, {}]) as session,
        ):
            assert await backend.screenshot() == b"masked-png"
        session.grab.assert_not_called()
        excluding.assert_called_once_with(frozenset({"Privacy Curtain", "Visual Approval Overlay"}))


class TestKey:
    @pytest.mark.asyncio
    async def test_input_library_failure_is_reported_not_raised(self) -> None:
        pyautogui = MagicMock()
        pyautogui.press.side_effect = RuntimeError("failsafe triggered")
        with patch.dict(sys.modules, {"pyautogui": pyautogui}):
            result = await win_backend.WindowsBackend().key(KeyCombo(frozenset(), "enter"))
        assert result.success is False
        assert result.error == "failsafe triggered"


class TestCheckPermissions:
    @pytest.mark.asyncio
    async def test_ready_when_both_libraries_exist(self) -> None:
        with patch.object(win_backend, "_check_import", return_value=True):
            status = await win_backend.WindowsBackend().check_permissions()
        assert (status.accessibility, status.screen_recording) == (True, True)
        assert status.screen_recording_capturable is None
        assert status.platform == "windows"
        assert status.settings_deeplinks == {}

    @pytest.mark.asyncio
    async def test_missing_libraries_come_with_guidance_links(self) -> None:
        with patch.object(win_backend, "_check_import", return_value=False):
            status = await win_backend.WindowsBackend().check_permissions(probe_capture=True)
        assert (status.accessibility, status.screen_recording) == (False, False)
        assert status.screen_recording_capturable is False
        assert set(status.settings_deeplinks) == {"accessibility", "screen_recording"}
        assert all(link.startswith("https://") for link in status.settings_deeplinks.values())

    @pytest.mark.parametrize(("probe_verdict", "expected"), [(True, True), (False, False)])
    @pytest.mark.asyncio
    async def test_capture_probe_verdict_is_reported_when_requested(self, probe_verdict: bool, expected: bool) -> None:
        with (
            patch.object(win_backend, "_check_import", return_value=True),
            patch.object(win_backend, "_probe_mss_capturable", return_value=probe_verdict) as probe,
        ):
            status = await win_backend.WindowsBackend().check_permissions(probe_capture=True)
        assert status.screen_recording_capturable is expected
        probe.assert_called_once_with()

    @pytest.mark.asyncio
    async def test_capture_probe_is_skipped_unless_requested(self) -> None:
        with (
            patch.object(win_backend, "_check_import", return_value=True),
            patch.object(win_backend, "_probe_mss_capturable") as probe,
        ):
            await win_backend.WindowsBackend().check_permissions()
        probe.assert_not_called()


class TestImportAndCaptureProbes:
    def test_check_import_reports_importable_modules_only(self) -> None:
        assert win_backend._check_import("json") is True
        assert win_backend._check_import("no_such_module_for_the_windows_backend") is False

    def test_single_monitor_layout_is_not_capturable(self) -> None:
        with _fake_mss([{}]):
            assert win_backend._probe_mss_capturable() is False

    @pytest.mark.parametrize("looks_capturable", [True, False])
    def test_primary_monitor_frame_decides_capturability(self, looks_capturable: bool) -> None:
        with (
            _fake_mss([{}, {}]),
            patch(_PNG_LOOKS_CAPTURABLE, return_value=looks_capturable) as judge,
        ):
            assert win_backend._probe_mss_capturable() is looks_capturable
        judge.assert_called_once_with(_PRIMARY_MONITOR_PNG)

    def test_unavailable_capture_library_is_not_capturable(self) -> None:
        with patch.dict(sys.modules, {"mss": None}):
            assert win_backend._probe_mss_capturable() is False


class TestDetectScreenInfo:
    """DPI awareness and scale fall back step by step; each rung must still report a usable size."""

    @staticmethod
    def _user32(width: int = 1280, height: int = 720) -> MagicMock:
        user32 = MagicMock()
        user32.GetSystemMetrics.side_effect = lambda index: width if index == 0 else height
        return user32

    def test_legacy_dpi_awareness_call_is_used_when_shcore_refuses(self) -> None:
        user32, shcore = self._user32(), MagicMock()
        shcore.SetProcessDpiAwareness.side_effect = OSError("E_ACCESSDENIED")
        user32.GetDpiForSystem.return_value = 192
        with patch.object(ctypes, "windll", _windll(user32=user32, shcore=shcore), create=True):
            assert win_backend._detect_screen_info() == (1280, 720, 2.0)
        user32.SetProcessDPIAware.assert_called_once_with()

    def test_device_context_dpi_is_used_when_system_dpi_is_unavailable(self) -> None:
        user32, gdi32 = self._user32(), MagicMock()
        user32.GetDpiForSystem.side_effect = AttributeError("GetDpiForSystem needs Windows 10 1607")
        user32.GetDC.return_value = 77
        gdi32.GetDeviceCaps.return_value = 120
        with patch.object(ctypes, "windll", _windll(user32=user32, shcore=MagicMock(), gdi32=gdi32), create=True):
            assert win_backend._detect_screen_info() == (1280, 720, 1.25)
        gdi32.GetDeviceCaps.assert_called_once_with(77, 88)
        user32.ReleaseDC.assert_called_once_with(None, 77)

    def test_unit_scale_is_kept_when_no_device_context_is_available(self) -> None:
        user32 = self._user32()
        user32.GetDpiForSystem.side_effect = AttributeError("GetDpiForSystem needs Windows 10 1607")
        user32.GetDC.return_value = 0
        with patch.object(ctypes, "windll", _windll(user32=user32, shcore=MagicMock(), gdi32=MagicMock()), create=True):
            assert win_backend._detect_screen_info() == (1280, 720, 1.0)
        user32.ReleaseDC.assert_not_called()


class TestActiveWindowTitle:
    def test_untitled_foreground_window_reads_as_empty(self) -> None:
        user32 = MagicMock()
        user32.GetWindowTextLengthW.return_value = 0
        with patch.object(ctypes, "windll", _windll(user32=user32), create=True):
            assert win_backend._get_active_window_title() == ""
        user32.GetWindowTextW.assert_not_called()

    def test_win32_failure_reads_as_empty(self) -> None:
        user32 = MagicMock()
        user32.GetForegroundWindow.side_effect = OSError("no interactive desktop")
        with patch.object(ctypes, "windll", _windll(user32=user32), create=True):
            assert win_backend._get_active_window_title() == ""
