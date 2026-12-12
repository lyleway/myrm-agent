"""Windows, Linux and dispatch branches of ScreenDetector, driven through patched OS surfaces.

The native probes only run on their own platform, so each test replaces the surface the probe reads
(``sys.platform``, ``ctypes.windll``, ``subprocess.run``, the container markers) and checks the verdict
mapping on any host. The macOS probe has its own suite in ``test_screen_detector.py``.
"""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from myrm_agent_harness.toolkits.computer_use.screen_detector import ScreenDetector
from myrm_agent_harness.toolkits.computer_use.types import ScreenLockState

_DESKTOP_SWITCHDESKTOP = 0x0100


class TestHeadlessDisplays:
    """Virtual framebuffer displays count as headless only inside a container or a CI runner."""

    def test_virtual_framebuffer_inside_a_container_is_headless(self) -> None:
        with (
            patch.dict(os.environ, {"DISPLAY": ":99"}, clear=True),
            patch("os.path.exists", return_value=True),
        ):
            assert ScreenDetector().is_headless is True

    def test_default_x_display_is_headless_off_macos_inside_a_container(self) -> None:
        with (
            patch.dict(os.environ, {"DISPLAY": ":0.0"}, clear=True),
            patch.object(sys, "platform", "linux"),
            patch("os.path.exists", return_value=True),
        ):
            assert ScreenDetector().is_headless is True

    @pytest.mark.parametrize(("ci_runner", "headless"), [(True, True), (False, False)])
    def test_virtual_framebuffer_outside_a_container_needs_a_ci_runner(self, ci_runner: bool, headless: bool) -> None:
        env = {"DISPLAY": ":99"}
        if ci_runner:
            env["GITHUB_ACTIONS"] = "true"
        with (
            patch.dict(os.environ, env, clear=True),
            patch("os.path.exists", return_value=False),
            patch("os.isatty", return_value=False),
        ):
            assert ScreenDetector().is_headless is headless

    def test_ordinary_display_is_not_headless(self) -> None:
        with patch.dict(os.environ, {"DISPLAY": ":1"}, clear=True):
            assert ScreenDetector().is_headless is False


class TestNativeProbeDispatch:
    @pytest.mark.parametrize(
        ("platform", "probe"),
        [("darwin", "_probe_macos"), ("win32", "_probe_windows"), ("linux", "_probe_linux")],
    )
    def test_each_platform_is_read_by_its_own_probe(self, platform: str, probe: str) -> None:
        with (
            patch.object(sys, "platform", platform),
            patch.object(ScreenDetector, probe, return_value=ScreenLockState.LOCKED) as routed,
        ):
            assert ScreenDetector()._probe_native_state() is ScreenLockState.LOCKED
        routed.assert_called_once_with()

    def test_platform_without_a_probe_reports_unlocked(self) -> None:
        with patch.object(sys, "platform", "freebsd14"):
            assert ScreenDetector()._probe_native_state() is ScreenLockState.UNLOCKED

    @pytest.mark.parametrize("probe", ["_probe_windows", "_probe_linux"])
    def test_probe_failure_reports_unknown_not_unlocked(self, probe: str) -> None:
        platform = "win32" if probe == "_probe_windows" else "linux"
        with (
            patch.object(sys, "platform", platform),
            patch.object(ScreenDetector, probe, side_effect=RuntimeError("probe crashed")),
        ):
            assert ScreenDetector()._probe_native_state() is ScreenLockState.UNKNOWN


class TestWindowsProbe:
    """OpenInputDesktop is refused while Winlogon owns the input desktop, which is how a lock shows."""

    @staticmethod
    def _user32_with_input_desktop(handle: int) -> MagicMock:
        user32 = MagicMock()
        user32.OpenInputDesktop.return_value = handle
        return user32

    def test_refused_input_desktop_means_locked(self) -> None:
        user32 = self._user32_with_input_desktop(0)
        with (
            patch.object(sys, "platform", "win32"),
            patch.object(ctypes, "windll", SimpleNamespace(user32=user32), create=True),
        ):
            assert ScreenDetector()._probe_windows() is ScreenLockState.LOCKED
        user32.CloseDesktop.assert_not_called()

    def test_openable_input_desktop_means_unlocked_and_is_released(self) -> None:
        user32 = self._user32_with_input_desktop(4242)
        with (
            patch.object(sys, "platform", "win32"),
            patch.object(ctypes, "windll", SimpleNamespace(user32=user32), create=True),
        ):
            assert ScreenDetector()._probe_windows() is ScreenLockState.UNLOCKED
        user32.OpenInputDesktop.assert_called_once_with(0, False, _DESKTOP_SWITCHDESKTOP)
        user32.CloseDesktop.assert_called_once_with(4242)

    def test_failing_win32_call_reports_unknown(self) -> None:
        user32 = MagicMock()
        user32.OpenInputDesktop.side_effect = OSError("access violation")
        with (
            patch.object(sys, "platform", "win32"),
            patch.object(ctypes, "windll", SimpleNamespace(user32=user32), create=True),
        ):
            assert ScreenDetector()._probe_windows() is ScreenLockState.UNKNOWN

    def test_off_windows_the_probe_cannot_tell(self) -> None:
        with patch.object(sys, "platform", "linux"):
            assert ScreenDetector()._probe_windows() is ScreenLockState.UNKNOWN


class TestLinuxProbe:
    """loginctl's LockedHint is the only signal; a missing or slow loginctl leaves the session unlocked."""

    @staticmethod
    def _loginctl_says(stdout: str) -> MagicMock:
        return MagicMock(return_value=subprocess.CompletedProcess(args=["loginctl"], returncode=0, stdout=stdout))

    def test_locked_hint_yes_means_locked(self) -> None:
        run = self._loginctl_says("LockedHint=yes\n")
        with patch("subprocess.run", run):
            assert ScreenDetector()._probe_linux() is ScreenLockState.LOCKED
        assert run.call_args.args[0] == ["loginctl", "show-session", "self", "-p", "LockedHint"]
        assert run.call_args.kwargs["timeout"] == 0.1

    def test_locked_hint_no_means_unlocked(self) -> None:
        with patch("subprocess.run", self._loginctl_says("LockedHint=no\n")):
            assert ScreenDetector()._probe_linux() is ScreenLockState.UNLOCKED

    @pytest.mark.parametrize(
        "failure",
        [FileNotFoundError("loginctl"), subprocess.TimeoutExpired(cmd="loginctl", timeout=0.1)],
    )
    def test_unavailable_loginctl_means_unlocked(self, failure: Exception) -> None:
        with patch("subprocess.run", MagicMock(side_effect=failure)):
            assert ScreenDetector()._probe_linux() is ScreenLockState.UNLOCKED
