"""The key entry of the desktop vision tool: key text is interpreted once, refused before any display I/O, and the
backend gets the spelling of its own platform.

Covers (a fake backend; no input event reaches the machine):
- Return, F5, ctrl+c, cmd+q and Prior arrive at the backend of each platform in that platform's names
- Return Tab, cmd-q, a lone printable operator, a blocked combination and a system action key are refused with their
  remedy before the foreground is read, a screenshot is taken or a key is sent
- the platform is the one of the backend's own class (the three real classes carry the names the routing reads), and
  ComputerSession.key_press forwards its string untouched
"""

from __future__ import annotations

import time
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from myrm_agent_harness.toolkits.code_execution.platform import OSType
from myrm_agent_harness.toolkits.computer_use.backends.linux.backend import LinuxBackend
from myrm_agent_harness.toolkits.computer_use.backends.macos.backend import MacOSBackend
from myrm_agent_harness.toolkits.computer_use.backends.windows.backend import WindowsBackend
from myrm_agent_harness.toolkits.computer_use.desktop_session import DesktopSession
from myrm_agent_harness.toolkits.computer_use.session import ComputerSession
from myrm_agent_harness.toolkits.computer_use.types import ActionResult, ComputerUseConfig, ExecutionMode
from tests.toolkits.computer_use._foreground_permission_support import NON_SENSITIVE_FG_INFO, make_backend

_VISION = "myrm_agent_harness.toolkits.computer_use.desktop_session.vision"


def _session(monkeypatch: pytest.MonkeyPatch, platform: OSType) -> tuple[DesktopSession, MagicMock]:
    """A desktop session on a fake backend that reports itself as *platform*."""
    backend = make_backend()
    backend.key = AsyncMock(return_value=ActionResult(success=True))
    config = ComputerUseConfig(execution_mode=ExecutionMode.foreground, screenshot_delay=0.0)
    session = DesktopSession(backend=backend, config=config)
    session._last_snapshot_time = time.time()
    monkeypatch.setattr(DesktopSession, "key_platform", property(lambda _self: platform))
    return session, backend


class TestKeyActionHandsTheBackendItsOwnSpelling:
    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("text", "macos", "windows", "linux"),
        [
            ("Return", "return", "enter", "Return"),
            ("F5", "f5", "f5", "F5"),
            ("ctrl+c", "ctrl+c", "ctrl+c", "ctrl+c"),
            ("cmd+q", "command+q", "win+q", "super+q"),
            ("Prior", "pageup", "pageup", "Prior"),
        ],
    )
    async def test_acceptance_keys(
        self, monkeypatch: pytest.MonkeyPatch, text: str, macos: str, windows: str, linux: str
    ) -> None:
        spellings: tuple[tuple[OSType, str], ...] = (("macos", macos), ("windows", windows), ("linux", linux))
        for platform, sent in spellings:
            session, backend = _session(monkeypatch, platform)

            with patch(f"{_VISION}.inspect_backend", return_value=NON_SENSITIVE_FG_INFO):
                reply = await session.desktop_vision_action(action="key", text=text)

            backend.key.assert_awaited_once_with(sent)
            assert not (isinstance(reply, str) and reply.startswith(("Error", "Safety"))), reply

    @pytest.mark.asyncio
    async def test_a_modifier_combination_with_an_operator_key_is_sent(self, monkeypatch: pytest.MonkeyPatch) -> None:
        session, backend = _session(monkeypatch, "macos")

        with patch(f"{_VISION}.inspect_backend", return_value=NON_SENSITIVE_FG_INFO):
            await session.desktop_vision_action(action="key", text="ctrl+/")

        backend.key.assert_awaited_once_with("ctrl+/")

    @pytest.mark.asyncio
    async def test_a_key_one_platform_lacks_is_refused_there_and_sent_where_it_exists(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """`playpause` has no macOS key code: the entry judges it against the backend's own platform."""
        sent: tuple[tuple[OSType, str | None], ...] = (
            ("macos", None),
            ("windows", "playpause"),
            ("linux", "XF86AudioPlay"),
        )
        for platform, spelling in sent:
            session, backend = _session(monkeypatch, platform)

            with patch(f"{_VISION}.inspect_backend", return_value=NON_SENSITIVE_FG_INFO) as foreground:
                reply = await session.desktop_vision_action(action="key", text="playpause")

            if spelling is None:
                assert isinstance(reply, str)
                assert reply.startswith("Error: The key 'playpause' does not exist on macOS."), reply
                assert "[REMEDY_HINT: " in reply
                foreground.assert_not_called()
                backend.key.assert_not_called()
            else:
                backend.key.assert_awaited_once_with(spelling)


class TestRefusedBeforeAnyDisplayIO:
    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("text", "reply_starts_with"),
        [
            ("Return Tab", "Error: Key part 'Return Tab' lists several keys separated by whitespace."),
            ("cmd-q", "Error: Unknown key name 'cmd-q': keys are joined with '+', not '-'."),
            ("*", "Safety: Rejected printable operator '*' as a key name."),
            ("cmd+shift+q", "Safety: Blocked dangerous key combination: meta+shift+q"),
            ("XF86PowerOff", "Safety: Blocked system action key 'XF86PowerOff'."),
        ],
    )
    async def test_refusal_carries_its_remedy_and_reaches_nothing(
        self, monkeypatch: pytest.MonkeyPatch, text: str, reply_starts_with: str
    ) -> None:
        session, backend = _session(monkeypatch, "linux")

        with patch(f"{_VISION}.inspect_backend") as foreground:
            reply = await session.desktop_vision_action(action="key", text=text)

        assert isinstance(reply, str)
        assert reply.startswith(reply_starts_with)
        assert "[REMEDY_HINT: " in reply or "Blocked dangerous key combination" in reply
        foreground.assert_not_called()
        backend.key.assert_not_called()
        backend.screenshot.assert_not_called()

    @pytest.mark.asyncio
    async def test_the_operator_refusal_reads_as_it_always_did(self, monkeypatch: pytest.MonkeyPatch) -> None:
        session, _backend = _session(monkeypatch, "macos")

        reply = await session.desktop_vision_action(action="key", text="*")

        assert reply == (
            "Safety: Rejected printable operator '*' as a key name. "
            "Use desktop_vision_tool action=type (or desktop_interact_tool type/set_value), "
            "or click the matching calculator/@dref button via desktop_interact_tool.\n"
            "[REMEDY_HINT: Printable operators are not keyboard key names. "
            "Use action=type to enter the character, or desktop_interact_tool "
            "to click the calculator/@dref button.]"
        )

    @pytest.mark.asyncio
    async def test_meta_l_is_blocked_where_it_locks_the_screen_and_sent_on_macos(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        blocked_on: tuple[tuple[OSType, bool], ...] = (("windows", True), ("linux", True), ("macos", False))
        for platform, blocked in blocked_on:
            session, backend = _session(monkeypatch, platform)

            with patch(f"{_VISION}.inspect_backend", return_value=NON_SENSITIVE_FG_INFO):
                reply = await session.desktop_vision_action(action="key", text="super+l")

            assert backend.key.await_count == (0 if blocked else 1), platform
            assert isinstance(reply, str) == blocked, platform


class TestKeyPlatform:
    @pytest.mark.parametrize(
        ("backend_class", "platform"),
        [(MacOSBackend, "macos"), (WindowsBackend, "windows"), (LinuxBackend, "linux")],
    )
    def test_the_session_reads_the_platform_from_its_real_backends_class(
        self, backend_class: type, platform: OSType
    ) -> None:
        # Unconstructed: a real backend's constructor reaches for native tools, and the routing reads only its class.
        session = ComputerSession(backend=object.__new__(backend_class), config=ComputerUseConfig())

        assert session.key_platform == platform

    def test_any_other_backend_takes_the_xdotool_names(self) -> None:
        session = ComputerSession(backend=MagicMock(), config=ComputerUseConfig())

        assert session.key_platform == "linux"


class TestSessionKeyPressIsAPlainForward:
    """The entry already interpreted the text; the session sends the string it was given."""

    @pytest.mark.asyncio
    async def test_key_press_hands_the_backend_the_string_as_given(self, monkeypatch: pytest.MonkeyPatch) -> None:
        backend = MagicMock()
        backend.key = AsyncMock(return_value=ActionResult(success=True))
        session = ComputerSession(backend=backend, config=ComputerUseConfig())
        screenshot = AsyncMock(return_value=ActionResult(success=True, screenshot_base64="x", screenshot_size=(1, 1)))
        monkeypatch.setattr(session, "take_screenshot", screenshot)

        result = await session.key_press("command+q")

        assert result.success is True
        assert result.screenshot_base64 == "x"
        backend.key.assert_awaited_once_with("command+q")
