"""Unit tests for ScreenDetector and physical sleep/lock screen gates in ComputerUse."""

from __future__ import annotations

import importlib
import math
import subprocess
import sys
import time
from unittest.mock import AsyncMock, MagicMock, PropertyMock, patch

import pytest

from myrm_agent_harness.toolkits.computer_use.backends.protocols import ComputerBackend
from myrm_agent_harness.toolkits.computer_use.desktop_session import DesktopSession
from myrm_agent_harness.toolkits.computer_use.keys import KeyCombo
from myrm_agent_harness.toolkits.computer_use.safety import (
    PhysicalSleepInterruptionError,
    ScreenLockedInterruptionError,
    check_screen_lock_safety,
    ensure_screen_safe,
)
from myrm_agent_harness.toolkits.computer_use.screen_detector import (
    ScreenDetector,
    hid_idle_seconds,
)
from myrm_agent_harness.toolkits.computer_use.session import ComputerSession
from myrm_agent_harness.toolkits.computer_use.types import (
    ActionResult,
    ScreenContext,
    ScreenInfo,
    ScreenLockState,
)


def _make_mock_backend() -> MagicMock:
    """A ``ComputerBackend``-shaped double; typed as the mock so call sites can script its return values."""
    backend = MagicMock(spec=ComputerBackend)
    backend.click = AsyncMock(return_value=ActionResult(success=True))
    backend.type_text = AsyncMock(return_value=ActionResult(success=True))
    backend.key = AsyncMock(return_value=ActionResult(success=True))
    backend.mouse_move = AsyncMock(return_value=ActionResult(success=True))
    backend.scroll = AsyncMock(return_value=ActionResult(success=True))
    backend.drag = AsyncMock(return_value=ActionResult(success=True))
    backend.wait = AsyncMock(return_value=ActionResult(success=True))
    backend.screenshot = AsyncMock(return_value=b"\x89PNG\r\n\x1a\nfake")
    backend.screen_info.return_value = ScreenInfo(width=1920, height=1080, dpi_scale=1.0)
    backend.screen_context.return_value = ScreenContext(active_window="Finder", mouse_x=100, mouse_y=100)
    backend.is_screen_locked.return_value = False
    backend.is_display_asleep.return_value = False
    return backend


class TestScreenDetector:
    def test_override_state(self) -> None:
        detector = ScreenDetector(cache_ttl_sec=1.0)
        assert detector.get_state() in (ScreenLockState.UNLOCKED, ScreenLockState.LOCKED, ScreenLockState.UNKNOWN)

        detector.set_override_state(ScreenLockState.LOCKED)
        assert detector.get_state() == ScreenLockState.LOCKED
        assert detector.is_locked() is True

        detector.set_override_state(ScreenLockState.SLEEPING)
        assert detector.get_state() == ScreenLockState.SLEEPING
        assert detector.is_locked() is True

        detector.set_override_state(ScreenLockState.UNLOCKED)
        assert detector.get_state() == ScreenLockState.UNLOCKED
        assert detector.is_locked() is False

    def test_ttl_caching(self) -> None:
        detector = ScreenDetector(cache_ttl_sec=0.5)
        # CI sets CI=true, which makes the detector report UNLOCKED before it ever probes the OS.
        with (
            patch.dict("os.environ", {}, clear=True),
            patch.object(detector, "_probe_native_state", return_value=ScreenLockState.UNLOCKED) as probe,
        ):
            # First call probes native
            s1 = detector.get_state()
            assert s1 == ScreenLockState.UNLOCKED
            assert probe.call_count == 1

            # Second call within TTL reuses cache
            s2 = detector.get_state()
            assert s2 == ScreenLockState.UNLOCKED
            assert probe.call_count == 1

            # Force refresh triggers probe
            s3 = detector.get_state(force_refresh=True)
            assert s3 == ScreenLockState.UNLOCKED
            assert probe.call_count == 2

    def test_headless_detection(self) -> None:
        detector = ScreenDetector()
        with patch.dict("os.environ", {"CI": "1"}):
            assert detector.is_headless is True
            assert detector.get_state() == ScreenLockState.UNLOCKED

        with patch.dict("os.environ", {"MYRM_HEADLESS": "1"}, clear=True):
            assert detector.is_headless is True
            assert detector.get_state() == ScreenLockState.UNLOCKED


@pytest.mark.skipif(sys.platform != "darwin", reason="Quartz session dictionary is macOS-only")
class TestMacOSProbe:
    """Quartz session-dictionary mapping; the live probe runs against the real OS."""

    def test_locked_session(self) -> None:
        with patch("Quartz.CGSessionCopyCurrentDictionary", return_value={"CGSSessionScreenIsLocked": 1}):
            assert ScreenDetector()._probe_macos() == ScreenLockState.LOCKED

    def test_display_shutdown_is_sleeping(self) -> None:
        with patch("Quartz.CGSessionCopyCurrentDictionary", return_value={"CGSSessionOnDisplayShutdown": 1}):
            assert ScreenDetector()._probe_macos() == ScreenLockState.SLEEPING

    def test_lock_wins_over_display_shutdown(self) -> None:
        session = {"CGSSessionScreenIsLocked": 1, "CGSSessionOnDisplayShutdown": 1}
        with patch("Quartz.CGSessionCopyCurrentDictionary", return_value=session):
            assert ScreenDetector()._probe_macos() == ScreenLockState.LOCKED

    @pytest.mark.parametrize("session", [{}, {"CGSSessionScreenIsLocked": 0}])
    def test_plain_session_is_unlocked(self, session: dict[str, int]) -> None:
        with patch("Quartz.CGSessionCopyCurrentDictionary", return_value=session):
            assert ScreenDetector()._probe_macos() == ScreenLockState.UNLOCKED

    def test_missing_session_is_unknown(self) -> None:
        """No session dictionary (e.g. no GUI session) fails closed instead of reporting UNLOCKED."""
        with patch("Quartz.CGSessionCopyCurrentDictionary", return_value=None):
            assert ScreenDetector()._probe_macos() == ScreenLockState.UNKNOWN

    def test_live_probe_is_fast_and_definite(self) -> None:
        detector = ScreenDetector()
        started = time.perf_counter()
        state = detector._probe_macos()
        elapsed = time.perf_counter() - started
        assert state in (ScreenLockState.UNLOCKED, ScreenLockState.LOCKED, ScreenLockState.SLEEPING)
        # The native call replaces a ~300 ms osascript spawn; stay far below that.
        assert elapsed < 0.1


class TestIsLockedOrUnknown:
    """The backend lock reading: locked or unreadable refuse; sleep and unlocked do not."""

    @pytest.mark.parametrize(
        ("state", "refuses"),
        [
            (ScreenLockState.LOCKED, True),
            (ScreenLockState.UNKNOWN, True),
            (ScreenLockState.SLEEPING, False),
            (ScreenLockState.UNLOCKED, False),
        ],
    )
    def test_locked_and_unknown_refuse_sleep_and_unlocked_do_not(self, state: ScreenLockState, refuses: bool) -> None:
        detector = ScreenDetector()
        detector.set_override_state(state)
        try:
            assert detector.is_locked_or_unknown() is refuses
        finally:
            detector.set_override_state(None)


class TestRequiresAuthentication:
    """Double criterion for the pre-typing gate: session flag AND kernel console lock bit."""

    @pytest.mark.parametrize("platform", ["linux", "win32"])
    def test_non_macos_platforms_never_demand(self, platform: str) -> None:
        with patch.object(sys, "platform", platform):
            assert ScreenDetector().requires_authentication() is False

    def test_unimportable_quartz_fails_closed_without_reading_the_kernel(self) -> None:
        with (
            patch.object(sys, "platform", "darwin"),
            patch.dict(sys.modules, {"Quartz": None}),
            patch("subprocess.run") as mock_run,
        ):
            assert ScreenDetector().requires_authentication() is False
        mock_run.assert_not_called()

    def test_failing_session_read_fails_closed_without_reading_the_kernel(self) -> None:
        quartz = MagicMock()
        quartz.CGSessionCopyCurrentDictionary.side_effect = RuntimeError("window server unavailable")
        with (
            patch.object(sys, "platform", "darwin"),
            patch.dict(sys.modules, {"Quartz": quartz}),
            patch("subprocess.run") as mock_run,
        ):
            assert ScreenDetector().requires_authentication() is False
        mock_run.assert_not_called()


@pytest.mark.skipif(sys.platform != "darwin", reason="Quartz session dictionary is macOS-only")
class TestRequiresAuthenticationMacOS:
    """Every unreadable input fails closed: no criterion, no typing."""

    def _locked_session(self) -> dict[str, int]:
        return {"CGSSessionScreenIsLocked": 1}

    def test_nil_session_dictionary_is_false(self) -> None:
        with (
            patch("Quartz.CGSessionCopyCurrentDictionary", return_value=None),
            patch("subprocess.run") as mock_run,
        ):
            assert ScreenDetector().requires_authentication() is False
            mock_run.assert_not_called()

    @pytest.mark.parametrize("session", [{}, {"CGSSessionScreenIsLocked": 0}])
    def test_missing_or_clear_flag_is_false(self, session: dict[str, int]) -> None:
        with (
            patch("Quartz.CGSessionCopyCurrentDictionary", return_value=session),
            patch("subprocess.run") as mock_run,
        ):
            assert ScreenDetector().requires_authentication() is False
            mock_run.assert_not_called()

    @staticmethod
    def _ioreg_stdout(console_locked: str) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(
            args=["ioreg"],
            returncode=0,
            stdout=f'+-o Root  <class IORegistryEntry>\n    {{\n      "IOConsoleLocked" = {console_locked}\n    }}\n',
        )

    def test_flag_true_with_console_bit_no_is_false(self) -> None:
        """Grace window: the flag is set while the kernel bit is still clear — typing would leak."""
        with (
            patch("Quartz.CGSessionCopyCurrentDictionary", return_value=self._locked_session()),
            patch("subprocess.run", return_value=self._ioreg_stdout("No")),
        ):
            assert ScreenDetector().requires_authentication() is False

    def test_flag_true_with_console_bit_yes_is_true(self) -> None:
        with (
            patch("Quartz.CGSessionCopyCurrentDictionary", return_value=self._locked_session()),
            patch("subprocess.run", return_value=self._ioreg_stdout("Yes")),
        ):
            assert ScreenDetector().requires_authentication() is True

    @pytest.mark.parametrize("run_behaviour", ["timeout", "nonzero-exit"])
    def test_ioreg_failure_or_nonzero_exit_is_false(self, run_behaviour: str) -> None:
        """A wedged registry query and a failing one both fail closed to "no typing"."""
        mock_run: MagicMock = (
            MagicMock(side_effect=subprocess.TimeoutExpired(cmd=["ioreg"], timeout=2.0))
            if run_behaviour == "timeout"
            else MagicMock(return_value=subprocess.CompletedProcess(args=["ioreg"], returncode=1, stdout=""))
        )
        with (
            patch("Quartz.CGSessionCopyCurrentDictionary", return_value=self._locked_session()),
            patch("subprocess.run", mock_run),
        ):
            assert ScreenDetector().requires_authentication() is False

    def test_unparseable_ioreg_output_is_false(self) -> None:
        with (
            patch("Quartz.CGSessionCopyCurrentDictionary", return_value=self._locked_session()),
            patch(
                "subprocess.run",
                return_value=subprocess.CompletedProcess(
                    args=["ioreg"], returncode=0, stdout="registry came back mangled"
                ),
            ),
        ):
            assert ScreenDetector().requires_authentication() is False


class TestProbeFailureReporting:
    def test_nil_session_dictionary_reports_unknown(self) -> None:
        detector = ScreenDetector()
        # CI exports CI=true, which makes the detector short-circuit to UNLOCKED before probing; and on a
        # Linux runner the native probe would dispatch to _probe_linux. This test is about what a failed
        # macOS probe reports, so pin both the headless verdict and the platform.
        with (
            patch.object(ScreenDetector, "is_headless", new_callable=PropertyMock, return_value=False),
            patch.object(sys, "platform", "darwin"),
            patch.object(detector, "_probe_macos", return_value=ScreenLockState.UNKNOWN),
        ):
            assert detector.get_state(force_refresh=True) == ScreenLockState.UNKNOWN
            assert detector.is_locked() is True

    def test_missing_quartz_reports_unknown_not_unlocked(self) -> None:
        detector = ScreenDetector()
        with (
            patch.object(ScreenDetector, "is_headless", new_callable=PropertyMock, return_value=False),
            patch.object(sys, "platform", "darwin"),
            patch.dict(sys.modules, {"Quartz": None}),
        ):
            assert detector._probe_native_state() == ScreenLockState.UNKNOWN
            assert detector.is_locked() is True


class TestHidIdleSeconds:
    """Human-presence primitive: only a proven idle time may be reported, everything else is None."""

    @pytest.mark.skipif(sys.platform != "darwin", reason="HID idle probe is macOS-only")
    def test_live_probe_reports_a_non_negative_reading(self) -> None:
        idle = hid_idle_seconds()
        assert idle is not None
        assert idle >= 0.0

    @pytest.mark.skipif(sys.platform != "darwin", reason="HID idle probe is macOS-only")
    def test_reads_hardware_state_for_any_input_event(self) -> None:
        """Presence must come from hardware sources: the combined session state also counts synthetic events."""
        # Resolved by name: the pyobjc stubs do not declare these framework constants, the real module has them.
        quartz = importlib.import_module("Quartz")

        with patch("Quartz.CGEventSourceSecondsSinceLastEventType", return_value=3.5) as probe:
            assert hid_idle_seconds() == 3.5
        probe.assert_called_once_with(quartz.kCGEventSourceStateHIDSystemState, quartz.kCGAnyInputEventType)

    @pytest.mark.skipif(sys.platform != "darwin", reason="HID idle probe is macOS-only")
    @pytest.mark.parametrize("reading", [math.nan, math.inf, -1.0])
    def test_unusable_reading_is_unknown(self, reading: float) -> None:
        """NaN would compare below no threshold and look like absence: it must surface as unknown instead."""
        with patch("Quartz.CGEventSourceSecondsSinceLastEventType", return_value=reading):
            assert hid_idle_seconds() is None

    @pytest.mark.skipif(sys.platform != "darwin", reason="HID idle probe is macOS-only")
    def test_probe_error_is_unknown(self) -> None:
        with patch("Quartz.CGEventSourceSecondsSinceLastEventType", side_effect=RuntimeError("probe broke")):
            assert hid_idle_seconds() is None

    def test_missing_quartz_is_unknown_not_idle(self) -> None:
        with patch.object(sys, "platform", "darwin"), patch.dict(sys.modules, {"Quartz": None}):
            assert hid_idle_seconds() is None

    @pytest.mark.parametrize("platform", ["win32", "linux"])
    def test_platforms_without_a_probe_are_unknown(self, platform: str) -> None:
        with patch.object(sys, "platform", platform):
            assert hid_idle_seconds() is None


class TestSafetyGuards:
    def test_check_screen_lock_safety(self) -> None:
        detector = ScreenDetector()
        detector.set_override_state(ScreenLockState.UNLOCKED)
        assert check_screen_lock_safety(detector) is None

        detector.set_override_state(ScreenLockState.LOCKED)
        msg = check_screen_lock_safety(detector)
        assert msg is not None
        assert "Screen is locked" in msg

        detector.set_override_state(ScreenLockState.SLEEPING)
        msg = check_screen_lock_safety(detector)
        assert msg is not None
        assert "Display is sleeping" in msg

    def test_ensure_screen_safe_raises(self) -> None:
        detector = ScreenDetector()
        detector.set_override_state(ScreenLockState.LOCKED)
        with pytest.raises(ScreenLockedInterruptionError):
            ensure_screen_safe(detector)

        detector.set_override_state(ScreenLockState.SLEEPING)
        with pytest.raises(PhysicalSleepInterruptionError):
            ensure_screen_safe(detector)

        detector.set_override_state(ScreenLockState.UNLOCKED)
        ensure_screen_safe(detector)  # Should not raise


@pytest.mark.asyncio
class TestComputerSessionInterruption:
    async def test_actions_blocked_when_locked(self) -> None:
        backend = _make_mock_backend()
        backend.is_screen_locked.return_value = True

        session = ComputerSession(backend=backend)

        with pytest.raises(ScreenLockedInterruptionError):
            await session.click_at(100, 100)
        assert backend.click.call_count == 0

        with pytest.raises(ScreenLockedInterruptionError):
            await session.type_text("secret_password\n")
        assert backend.type_text.call_count == 0

        with pytest.raises(ScreenLockedInterruptionError):
            await session.key_press(KeyCombo(frozenset(), "enter"))
        assert backend.key.call_count == 0

        with pytest.raises(ScreenLockedInterruptionError):
            await session.mouse_move_to(200, 200)
        assert backend.mouse_move.call_count == 0

        with pytest.raises(ScreenLockedInterruptionError):
            await session.scroll_at(200, 200, "down")
        assert backend.scroll.call_count == 0

        with pytest.raises(ScreenLockedInterruptionError):
            await session.drag(10, 10, 50, 50)
        assert backend.drag.call_count == 0

    async def test_actions_blocked_when_sleeping(self) -> None:
        backend = _make_mock_backend()
        backend.is_display_asleep.return_value = True

        session = ComputerSession(backend=backend)

        with pytest.raises(PhysicalSleepInterruptionError):
            await session.click_at(100, 100)
        assert backend.click.call_count == 0

    async def test_reanchor_visual_state(self) -> None:
        backend = _make_mock_backend()
        session = ComputerSession(backend=backend)
        session._last_screenshot_bytes = b"cached"

        session.reanchor_visual_state()
        assert session._last_screenshot_bytes is None
        assert session.scaler is None


@pytest.mark.asyncio
class TestDesktopSessionInterruption:
    async def test_desktop_snapshot_aborted_when_locked(self) -> None:
        backend = _make_mock_backend()
        backend.is_screen_locked.return_value = True

        session = DesktopSession(backend=backend)
        res = await session.desktop_snapshot()
        assert isinstance(res, str)
        assert "Safety: Desktop screen is locked" in res

    async def test_desktop_interact_and_vision_aborted_when_locked(self) -> None:
        backend = _make_mock_backend()
        backend.is_screen_locked.return_value = True

        session = DesktopSession(backend=backend)
        res_interact = await session.desktop_interact("ref1", "click")
        assert "Safety: Screen is locked" in str(res_interact)
        assert backend.click.call_count == 0

        res_vision = await session.desktop_vision_action("left_click", coordinate=[100, 100])
        assert "Safety: Screen is locked" in str(res_vision)
        assert backend.click.call_count == 0


@pytest.mark.skipif(sys.platform != "darwin", reason="macos_input drives Quartz CGEvent")
def test_macos_input_write_interrupted_when_locked() -> None:
    from myrm_agent_harness.toolkits.computer_use.backends.macos import input as macos_input
    from myrm_agent_harness.toolkits.computer_use.screen_detector import get_default_screen_detector

    detector = get_default_screen_detector()
    detector.set_override_state(ScreenLockState.LOCKED)
    try:
        with pytest.raises(ScreenLockedInterruptionError):
            macos_input.write("hello_world")
    finally:
        detector.set_override_state(None)
