"""The key entry of the desktop vision tool: key text is interpreted once, refused before any display I/O, and the
backend gets the canonical combination (each backend spells it in its own platform's key names).

Covers (a fake backend; no input event reaches the machine):
- Return, F5, ctrl+c, cmd+q, Prior and ctrl++ arrive at the backend of each platform as the same canonical combination
- Return Tab, cmd-q, a lone printable operator, a blocked combination and a system action key are refused with their
  remedy before the foreground is read, a screenshot is taken or a key is sent
- every refusal leaves one audit record (blocked or rejected, a reason without the key text, the tool call it belongs
  to), and a key that is sent leaves none
- the platform is the one of the backend's own class (the three real classes carry the names the routing reads), and
  ComputerSession.key_press forwards its combination untouched
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from myrm_agent_harness.core.context_vars import current_tool_call_id_var
from myrm_agent_harness.core.security.audit import DecisionKind, get_audit_entries, reset_audit_log
from myrm_agent_harness.toolkits.code_execution.platform import OSType
from myrm_agent_harness.toolkits.computer_use.backends.linux.backend import LinuxBackend
from myrm_agent_harness.toolkits.computer_use.backends.macos.backend import MacOSBackend
from myrm_agent_harness.toolkits.computer_use.backends.windows.backend import WindowsBackend
from myrm_agent_harness.toolkits.computer_use.desktop_session import DesktopSession
from myrm_agent_harness.toolkits.computer_use.keys import KeyCombo
from myrm_agent_harness.toolkits.computer_use.session import ComputerSession
from myrm_agent_harness.toolkits.computer_use.types import ActionResult, ComputerUseConfig, ExecutionMode
from tests.toolkits.computer_use._foreground_permission_support import NON_SENSITIVE_FG_INFO, make_backend

_VISION = "myrm_agent_harness.toolkits.computer_use.desktop_session.vision"
_PLATFORMS: tuple[OSType, ...] = ("macos", "windows", "linux")


def _session(monkeypatch: pytest.MonkeyPatch, platform: OSType) -> tuple[DesktopSession, MagicMock]:
    """A desktop session on a fake backend that reports itself as *platform*."""
    backend = make_backend()
    backend.key = AsyncMock(return_value=ActionResult(success=True))
    config = ComputerUseConfig(execution_mode=ExecutionMode.foreground, screenshot_delay=0.0)
    session = DesktopSession(backend=backend, config=config)
    session._last_snapshot_time = time.time()
    monkeypatch.setattr(DesktopSession, "key_platform", property(lambda _self: platform))
    return session, backend


class TestKeyActionHandsTheBackendTheCanonicalCombination:
    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("text", "combo"),
        [
            ("Return", KeyCombo(frozenset(), "enter")),
            ("F5", KeyCombo(frozenset(), "f5")),
            ("ctrl+c", KeyCombo(frozenset({"ctrl"}), "c")),
            ("cmd+q", KeyCombo(frozenset({"meta"}), "q")),
            ("Prior", KeyCombo(frozenset(), "pageup")),
            ("ctrl++", KeyCombo(frozenset({"ctrl"}), "+")),
        ],
    )
    async def test_acceptance_keys(self, monkeypatch: pytest.MonkeyPatch, text: str, combo: KeyCombo) -> None:
        for platform in _PLATFORMS:
            session, backend = _session(monkeypatch, platform)

            with patch(f"{_VISION}.inspect_backend", return_value=NON_SENSITIVE_FG_INFO):
                reply = await session.desktop_vision_action(action="key", text=text)

            backend.key.assert_awaited_once_with(combo)
            assert not (isinstance(reply, str) and reply.startswith(("Error", "Safety"))), reply

    @pytest.mark.asyncio
    async def test_a_modifier_combination_with_an_operator_key_is_sent(self, monkeypatch: pytest.MonkeyPatch) -> None:
        session, backend = _session(monkeypatch, "macos")

        with patch(f"{_VISION}.inspect_backend", return_value=NON_SENSITIVE_FG_INFO):
            await session.desktop_vision_action(action="key", text="ctrl+/")

        backend.key.assert_awaited_once_with(KeyCombo(frozenset({"ctrl"}), "/"))

    @pytest.mark.asyncio
    async def test_a_key_one_platform_lacks_is_refused_there_and_sent_where_it_exists(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """`playpause` has no macOS key code: the entry judges it against the backend's own platform."""
        delivered: tuple[tuple[OSType, bool], ...] = (("macos", False), ("windows", True), ("linux", True))
        for platform, is_sent in delivered:
            session, backend = _session(monkeypatch, platform)

            with patch(f"{_VISION}.inspect_backend", return_value=NON_SENSITIVE_FG_INFO) as foreground:
                reply = await session.desktop_vision_action(action="key", text="playpause")

            if is_sent:
                backend.key.assert_awaited_once_with(KeyCombo(frozenset(), "playpause"))
            else:
                assert isinstance(reply, str)
                assert reply.startswith("Error: The key 'playpause' does not exist on macOS."), reply
                assert "[REMEDY_HINT: " in reply
                foreground.assert_not_called()
                backend.key.assert_not_called()


class TestRefusedBeforeAnyDisplayIO:
    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("text", "reply_starts_with", "has_remedy"),
        [
            ("Return Tab", "Error: Key part 'Return Tab' lists several keys separated by whitespace.", True),
            ("cmd-q", "Error: Unknown key name 'cmd-q': keys are joined with '+', not '-'.", True),
            ("*", "Safety: Rejected printable operator '*' as a key name.", True),
            ("cmd+shift+q", "Safety: Blocked dangerous key combination: meta+shift+q", False),
            ("XF86PowerOff", "Safety: Blocked system action key 'XF86PowerOff'.", True),
        ],
    )
    async def test_refusal_reaches_nothing_and_only_a_blocked_combination_lacks_a_remedy(
        self, monkeypatch: pytest.MonkeyPatch, text: str, reply_starts_with: str, has_remedy: bool
    ) -> None:
        session, backend = _session(monkeypatch, "linux")

        with patch(f"{_VISION}.inspect_backend") as foreground:
            reply = await session.desktop_vision_action(action="key", text=text)

        assert isinstance(reply, str)
        assert reply.startswith(reply_starts_with)
        assert ("[REMEDY_HINT: " in reply) is has_remedy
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


class TestRefusalsLeaveAnAuditRecord:
    """The reply reaches the model; the record is what a person looks at afterwards, so it must hold no key text."""

    @pytest.fixture(autouse=True)
    def _audit_log(self) -> Iterator[None]:
        reset_audit_log()
        yield
        reset_audit_log()

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("text", "platform", "decision", "reason"),
        [
            ("cmd+shift+q", "macos", "DESKTOP_KEY_BLOCKED", "Key combination on the block list: meta+shift+q"),
            (
                "cmd+option+shift+backspace",
                "macos",
                "DESKTOP_KEY_BLOCKED",
                "Key combination on the block list: meta+shift+backspace",
            ),
            ("ctrl+alt+F2", "linux", "DESKTOP_KEY_BLOCKED", "Key combination on the block list: ctrl+alt+f2"),
            ("super+l", "windows", "DESKTOP_KEY_BLOCKED", "Key combination on the block list: meta+l"),
            ("XF86PowerOff", "linux", "DESKTOP_KEY_BLOCKED", "System action key"),
            ("*", "macos", "DESKTOP_KEY_REJECTED", "Lone printable operator as key text"),
            ("cmd-q", "macos", "DESKTOP_KEY_REJECTED", "Key text outside the key grammar or vocabulary"),
        ],
    )
    async def test_one_record_per_refusal_with_the_reason_of_its_class(
        self, monkeypatch: pytest.MonkeyPatch, text: str, platform: OSType, decision: DecisionKind, reason: str
    ) -> None:
        session, backend = _session(monkeypatch, platform)

        await session.desktop_vision_action(action="key", text=text)

        [entry] = get_audit_entries()
        assert (entry.tool_name, entry.decision, entry.reason) == ("desktop_vision_tool", decision, reason)
        assert entry.tool_call_id is None
        backend.key.assert_not_called()

    @pytest.mark.asyncio
    @pytest.mark.parametrize("text", ["command+optionleft+backspace", "ctrl+altleft+delete", "ctrl+alt+F2", "super+l"])
    async def test_the_chords_the_strict_match_let_through_are_refused_on_linux(
        self, monkeypatch: pytest.MonkeyPatch, text: str
    ) -> None:
        session, backend = _session(monkeypatch, "linux")

        reply = await session.desktop_vision_action(action="key", text=text)

        assert isinstance(reply, str)
        assert reply.startswith("Safety: Blocked dangerous key combination: ")
        assert [entry.decision for entry in get_audit_entries()] == ["DESKTOP_KEY_BLOCKED"]
        backend.key.assert_not_called()

    @pytest.mark.asyncio
    @pytest.mark.parametrize("text", ["cmd+q", "alt+Tab", "ctrl+/"])
    async def test_a_key_that_is_sent_leaves_no_record(self, monkeypatch: pytest.MonkeyPatch, text: str) -> None:
        session, backend = _session(monkeypatch, "linux")

        with patch(f"{_VISION}.inspect_backend", return_value=NON_SENSITIVE_FG_INFO):
            await session.desktop_vision_action(action="key", text=text)

        backend.key.assert_awaited_once()
        assert get_audit_entries() == []

    @pytest.mark.asyncio
    async def test_the_record_belongs_to_the_tool_call_that_made_it(self, monkeypatch: pytest.MonkeyPatch) -> None:
        session, _backend = _session(monkeypatch, "linux")
        token = current_tool_call_id_var.set("call-7")
        try:
            await session.desktop_vision_action(action="key", text="alt+F4")
        finally:
            current_tool_call_id_var.reset(token)

        [entry] = get_audit_entries()
        assert entry.tool_call_id == "call-7"

    @pytest.mark.asyncio
    async def test_no_record_for_a_call_without_key_text(self, monkeypatch: pytest.MonkeyPatch) -> None:
        session, _backend = _session(monkeypatch, "linux")

        reply = await session.desktop_vision_action(action="key", text=None)

        assert reply == "Error: text (key combo) is required for key action"
        assert get_audit_entries() == []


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
    """The entry already interpreted the text; the session sends the combination it was given."""

    @pytest.mark.asyncio
    async def test_key_press_hands_the_backend_the_combination_as_given(self, monkeypatch: pytest.MonkeyPatch) -> None:
        combo = KeyCombo(frozenset({"meta"}), "q")
        backend = MagicMock()
        backend.key = AsyncMock(return_value=ActionResult(success=True))
        session = ComputerSession(backend=backend, config=ComputerUseConfig())
        screenshot = AsyncMock(return_value=ActionResult(success=True, screenshot_base64="x", screenshot_size=(1, 1)))
        monkeypatch.setattr(session, "take_screenshot", screenshot)

        result = await session.key_press(combo)

        assert result.success is True
        assert result.screenshot_base64 == "x"
        backend.key.assert_awaited_once_with(combo)
