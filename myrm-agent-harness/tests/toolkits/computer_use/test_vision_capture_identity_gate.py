"""A screenshot needs the application in front to be named, on the platform that always can name it.

Without macOS Accessibility the foreground probe is blank, and a blank identity matches no entry of the sensitive-app
list: before the gate a password manager in front was captured and sent to the model, while the input actions were
refused in that state. The probe, the light read and the session run as they are; only the leaves under them are
replaced: the accessibility capture raises the permission error, the light read's osascript is a recorded answer.
"""

from __future__ import annotations

import logging
import subprocess
from collections.abc import Iterator
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from myrm_agent_harness.toolkits.computer_use.desktop_session import DesktopSession
from myrm_agent_harness.toolkits.computer_use.dref.errors import AXPermissionRequiredError
from myrm_agent_harness.toolkits.computer_use.types import (
    ActionResult,
    ComputerUseConfig,
    DesktopVisionAction,
    ScreenContext,
    ScreenInfo,
)

_PACKAGE = "myrm_agent_harness.toolkits.computer_use"
_PROBE = f"{_PACKAGE}.perception.macos_ax.foreground.capture_ax_snapshot"
_LOG = f"{_PACKAGE}.desktop_session"

# The three ways a screenshot reaches the model: the capture tool and the two capture verbs of the vision tool.
_ENTRIES = ["tool", "capture", "screenshot"]
_ENTRY_IDS = ["capture-tool", "capture-action", "screenshot-action"]


def _session(platform: str) -> DesktopSession:
    backend = MagicMock()
    backend.__class__.__name__ = platform
    backend.screen_info.return_value = ScreenInfo(width=1920, height=1080, dpi_scale=1.0)
    backend.screen_context.return_value = ScreenContext(active_window="Front", mouse_x=1, mouse_y=2)
    session = DesktopSession(backend=backend, config=ComputerUseConfig())
    session._screen_guard = MagicMock()
    session._screen_guard.refusal = AsyncMock(return_value=None)
    session._ensure_not_user_takeover = AsyncMock()
    session.take_screenshot = AsyncMock(
        return_value=ActionResult(success=True, screenshot_base64="img", screenshot_size=(1920, 1080))
    )
    return session


async def _capture(session: DesktopSession, entry: str) -> str | list[object]:
    if entry == "tool":
        return await session.desktop_vision_capture()
    action: DesktopVisionAction = "capture" if entry == "capture" else "screenshot"
    return await session.desktop_vision_action(action=action)


def _osascript_answer(stdout: str) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(args=[], returncode=0, stdout=stdout, stderr="")


@pytest.fixture
def without_accessibility() -> Iterator[None]:
    """The tree walk of the probe is refused, as it is while the permission is missing or revoked."""
    with patch(_PROBE, side_effect=AXPermissionRequiredError("macOS")):
        yield


@pytest.fixture
def macos() -> DesktopSession:
    return _session("MacOSBackend")


@pytest.mark.usefixtures("without_accessibility")
@pytest.mark.parametrize("entry", _ENTRIES, ids=_ENTRY_IDS)
class TestMacOsWithoutAccessibility:
    async def test_a_sensitive_app_the_light_read_names_is_refused(self, macos: DesktopSession, entry: str) -> None:
        with patch(
            "subprocess.run", return_value=_osascript_answer("1Password 7|||Vaults|||com.1password.1password7\n")
        ):
            reply = await _capture(macos, entry)

        assert isinstance(reply, str)
        assert "Cannot view the screen" in reply
        assert "sensitive application" in reply
        macos.take_screenshot.assert_not_awaited()

    async def test_an_ordinary_app_the_light_read_names_is_captured(self, macos: DesktopSession, entry: str) -> None:
        with patch("subprocess.run", return_value=_osascript_answer("Notes|||Todo|||com.apple.Notes\n")) as osascript:
            reply = await _capture(macos, entry)

        assert isinstance(reply, list)
        macos.take_screenshot.assert_awaited_once()
        assert osascript.call_count == 1

    @pytest.mark.parametrize(
        "answer",
        [
            pytest.param(_osascript_answer("|||||||||\n"), id="names-nothing"),
            pytest.param(
                subprocess.CompletedProcess(args=[], returncode=1, stdout="", stderr="denied"), id="script-fails"
            ),
            pytest.param(subprocess.TimeoutExpired(cmd="osascript", timeout=5), id="times-out"),
            pytest.param(OSError(24, "Too many open files"), id="cannot-launch"),
            pytest.param(UnicodeDecodeError("utf-8", b"\xe9", 0, 1, "unexpected end of data"), id="does-not-decode"),
        ],
    )
    async def test_an_app_no_read_can_name_is_refused(
        self, macos: DesktopSession, entry: str, answer: object, caplog: pytest.LogCaptureFixture
    ) -> None:
        leaf = {"side_effect": answer} if isinstance(answer, BaseException) else {"return_value": answer}

        with caplog.at_level(logging.INFO, logger=_LOG), patch("subprocess.run", **leaf):
            reply = await _capture(macos, entry)

        assert isinstance(reply, str)
        assert reply.startswith("Safety: Cannot view the screen. The application in front could not be identified")
        assert "Ask the user to grant Accessibility access" in reply
        assert "calling this tool again with the same arguments" in reply
        macos.take_screenshot.assert_not_awaited()
        assert any("reason=unidentified_app" in record.getMessage() for record in caplog.records)


class TestWhereABlankIdentityIsTheNormalState:
    async def test_a_named_probe_needs_no_light_read(self, macos: DesktopSession) -> None:
        notes = {"app_name": "Notes", "window_title": "", "app_id": ""}

        with (
            patch(f"{_PACKAGE}.desktop_session.vision.inspect_backend", return_value=notes),
            patch("subprocess.run") as osascript,
        ):
            reply = await macos.desktop_vision_capture()

        assert isinstance(reply, list)
        osascript.assert_not_called()

    @pytest.mark.parametrize("platform", ["WindowsBackend", "LinuxBackend", "UnknownBackend"])
    @pytest.mark.parametrize("entry", _ENTRIES, ids=_ENTRY_IDS)
    async def test_an_unnamed_app_does_not_refuse_the_capture(self, platform: str, entry: str) -> None:
        """Windows has no read short of the UIA tree and X11 has none under Wayland: blank says nothing there."""
        session = _session(platform)
        blank = {"app_name": "", "window_title": "", "app_id": ""}

        with (
            patch(f"{_PACKAGE}.desktop_session.vision.inspect_backend", return_value=blank),
            patch(f"{_PACKAGE}.perception.ax_dispatch.linux_x11.read_foreground_meta", return_value=("", "")),
        ):
            reply = await _capture(session, entry)

        assert isinstance(reply, list)
        session.take_screenshot.assert_awaited_once()

    @pytest.mark.parametrize("entry", _ENTRIES, ids=_ENTRY_IDS)
    async def test_a_sensitive_app_the_light_read_names_is_refused_there_too(self, entry: str) -> None:
        session = _session("LinuxBackend")
        blank = {"app_name": "", "window_title": "", "app_id": ""}

        with (
            patch(f"{_PACKAGE}.desktop_session.vision.inspect_backend", return_value=blank),
            patch(f"{_PACKAGE}.perception.ax_dispatch.linux_x11.read_foreground_meta", return_value=("KeePassXC", "")),
        ):
            reply = await _capture(session, entry)

        assert isinstance(reply, str)
        assert "Cannot view the screen" in reply
        session.take_screenshot.assert_not_awaited()
