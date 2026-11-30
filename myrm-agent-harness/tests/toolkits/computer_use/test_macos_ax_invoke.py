"""Tests for invoke_ax_element in the macos_ax package and its dispatcher route.

Covers:
- invoke_ax_element: targeted invoke, unsupported actions, timeout, permission, the delivered action of every verb
  (type and scroll are refused as unsupported), a launch the kernel refuses for its arguments' size (on macOS also
  asked of the real kernel), and a string no process can be given (NUL, a surrogate that stands for no byte) that is
  refused before any launch
- the role and name the capture reported travel to the script, and its STALE and UNSUPPORTED answers are failures
  that prove nothing was delivered
- ax_dispatch.invoke_element: the macOS route passes the app name and the element's identity to the script
"""

from __future__ import annotations

import errno
import subprocess
import sys
from typing import get_args
from unittest.mock import MagicMock, patch

import pytest

from myrm_agent_harness.toolkits.computer_use.perception.ax_result import AxFailure
from myrm_agent_harness.toolkits.computer_use.perception.macos_ax.invoke import invoke_ax_element
from myrm_agent_harness.toolkits.computer_use.types import DESKTOP_TEXT_ACTIONS, DesktopInteractAction

# fill_credential never reaches the invoker (desktop_interact turns it into fill first); the other two are refused.
_NOT_PERFORMED = {"fill_credential", "type", "scroll"}

# What a capture reported for the element: the script acts only on an element that still reads like this.
_SEND = {"role": "AXButton", "name": "Send"}


def _answer(stdout: str = "OK") -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(args=[], returncode=0, stdout=stdout, stderr="")


class TestInvokeAxElement:
    def test_unsupported_action(self) -> None:
        result = invoke_ax_element("1", "delete", **_SEND)
        assert not result.success
        assert "Unsupported" in result.error

    def test_pattern_actions_supported(self) -> None:
        with patch("subprocess.run", return_value=_answer()):
            for action_name in ["toggle", "expand", "collapse", "invoke", "check", "uncheck"]:
                result = invoke_ax_element("1", action_name, **_SEND)
                assert result.success

    def test_click_success(self) -> None:
        with patch("subprocess.run", return_value=_answer()):
            result = invoke_ax_element("1", "click", **_SEND)
            assert result.success

    def test_fill_success(self) -> None:
        with patch("subprocess.run", return_value=_answer()):
            result = invoke_ax_element("1", "fill", text="hello", **_SEND)
            assert result.success

    def test_targeted_invoke_with_app_name(self) -> None:
        with patch("subprocess.run", return_value=_answer()) as mock_run:
            result = invoke_ax_element("1", "click", app_name="TextEdit", **_SEND)
            assert result.success
            script_arg = mock_run.call_args[0][0][2]
            assert "TextEdit" in script_arg
            assert "frontmost" not in script_arg

    def test_invoke_without_app_name_uses_frontmost(self) -> None:
        with patch("subprocess.run", return_value=_answer()) as mock_run:
            result = invoke_ax_element("1", "click", **_SEND)
            assert result.success
            script_arg = mock_run.call_args[0][0][2]
            assert "frontmost" in script_arg

    def test_timeout(self) -> None:
        with patch(
            "subprocess.run",
            side_effect=subprocess.TimeoutExpired(cmd="osascript", timeout=10),
        ):
            result = invoke_ax_element("1", "click", **_SEND)
            assert not result.success
            assert "timed out" in result.error

    def test_arguments_too_long_for_one_process_are_refused_before_the_script_runs(self) -> None:
        # About a megabyte of arguments is the most a process takes: a control that is a whole document does not fit,
        # and the script never ran, so nothing reached the element.
        with patch("subprocess.run", side_effect=OSError(errno.E2BIG, "Argument list too long")):
            result = invoke_ax_element("1", "click", role="AXTextArea", name="x")
        assert result.failure is AxFailure.UNSUPPORTED

    @pytest.mark.skipif(sys.platform != "darwin", reason="osascript and its limit on arguments are macOS's")
    def test_the_kernel_itself_refuses_a_name_of_two_megabytes(self) -> None:
        # Unmocked: that the kernel answers E2BIG, and that Python raises it as that error, is the system's to say.
        # The application does not exist, so a launch that went through anyway would still reach no element.
        name = "x" * 2_000_000
        result = invoke_ax_element("1", "click", app_name="SdcNoSuchApplication", role="AXTextArea", name=name)

        assert result.failure is AxFailure.UNSUPPORTED
        assert "too long" in result.error

    def test_any_other_launch_failure_is_not_classified(self) -> None:
        with patch("subprocess.run", side_effect=OSError(errno.EMFILE, "Too many open files")), pytest.raises(OSError):
            invoke_ax_element("1", "click", **_SEND)

    @pytest.mark.parametrize(
        ("text", "name"),
        [("hello", "a\x00b"), ("a\x00b", "x"), ("hello", "a\ud800b"), ("a\ud800b", "x")],
        ids=["nul-in-name", "nul-in-text", "surrogate-in-name", "surrogate-in-text"],
    )
    def test_a_string_no_process_can_be_given_is_refused_before_the_script_runs(self, text: str, name: str) -> None:
        # A NUL ends a C string and a surrogate that stands for no byte has no encoding, so Python refuses the launch:
        # nothing reached the element and the coordinate fallback may take over, as it does for oversized arguments.
        with patch("subprocess.run", return_value=_answer()) as mock_run:
            result = invoke_ax_element("1", "fill", text, role="AXTextField", name=name)
        assert result.failure is AxFailure.UNSUPPORTED
        mock_run.assert_not_called()

    def test_an_application_name_no_process_can_be_given_is_refused_too(self) -> None:
        # The name enters the script text, which is itself an argument of the launch.
        with patch("subprocess.run", return_value=_answer()) as mock_run:
            result = invoke_ax_element("1", "click", app_name="a\x00b", **_SEND)
        assert result.failure is AxFailure.UNSUPPORTED
        mock_run.assert_not_called()

    @pytest.mark.parametrize(
        "value",
        ["日本語", "😀", "a\udc80b", 'say "hi" \\ done', "line\nbreak\ttab"],
        ids=["cjk", "astral", "escaped-byte-surrogate", "quote-and-backslash", "line-break-and-tab"],
    )
    def test_every_other_string_still_reaches_the_script(self, value: str) -> None:
        with patch("subprocess.run", return_value=_answer()) as mock_run:
            result = invoke_ax_element("1", "fill", value, role="AXTextField", name=value)
        assert result.success
        assert mock_run.call_args[0][0][-3:] == [value, "AXTextField", value]

    @pytest.mark.parametrize(
        ("app_name", "launches"),
        [("a\ud800b", False), ("a\udc80b", True)],
        ids=["no-byte-surrogate", "escaped-byte-surrogate"],
    )
    def test_an_application_name_follows_the_same_launch_rule(self, app_name: str, launches: bool) -> None:
        # The name is written into the script text, an argument of the launch like the name and text of the element.
        with patch("subprocess.run", return_value=_answer()) as mock_run:
            result = invoke_ax_element("1", "click", app_name=app_name, **_SEND)
        assert mock_run.called is launches
        assert result.success is launches
        assert launches or result.failure is AxFailure.UNSUPPORTED

    def test_permission_error(self) -> None:
        mock_result = subprocess.CompletedProcess(
            args=[], returncode=1, stdout="", stderr="not allowed assistive access"
        )
        with patch("subprocess.run", return_value=mock_result):
            result = invoke_ax_element("1", "click", **_SEND)
            assert not result.success
            assert "permission" in result.error.lower()

    def test_double_click_normalized(self) -> None:
        with patch("subprocess.run", return_value=_answer()) as mock_run:
            result = invoke_ax_element("1", "double_click", **_SEND)
            assert result.success
            call_args = mock_run.call_args[0][0]
            assert call_args[3] == "click"

    @pytest.mark.parametrize("action", [a for a in get_args(DesktopInteractAction) if a not in _NOT_PERFORMED])
    def test_every_verb_of_the_tool_vocabulary_is_delivered_as_its_class(self, action: str) -> None:
        with patch("subprocess.run", return_value=_answer()) as mock_run:
            result = invoke_ax_element("1", action, text="hello", **_SEND)
        assert result.success
        assert mock_run.call_args[0][0][3] == ("fill" if action in DESKTOP_TEXT_ACTIONS else "click")

    @pytest.mark.parametrize("action", ["type", "scroll"])
    def test_a_verb_the_script_cannot_perform_is_refused_as_unsupported(self, action: str) -> None:
        # type is then typed by the caller's coordinate fallback; scroll has no native route on any platform.
        with patch("subprocess.run") as mock_run:
            result = invoke_ax_element("1", action, text="hello", **_SEND)
        assert result.failure is AxFailure.UNSUPPORTED
        mock_run.assert_not_called()


class TestTheElementIsCheckedBeforeItIsActedOn:
    def test_the_script_is_given_the_role_and_name_the_capture_reported(self) -> None:
        with patch("subprocess.run", return_value=_answer()) as mock_run:
            invoke_ax_element("7", "fill", text="hello", **_SEND)

        argv = mock_run.call_args[0][0]
        assert argv[3:] == ["fill", "7", "hello", "AXButton", "Send"]

    def test_an_element_without_a_name_is_checked_by_its_empty_name(self) -> None:
        with patch("subprocess.run", return_value=_answer()) as mock_run:
            invoke_ax_element("7", "click", role="AXTextField", name="")

        assert mock_run.call_args[0][0][-2:] == ["AXTextField", ""]

    def test_a_different_element_at_the_position_is_stale_and_nothing_was_sent(self) -> None:
        with patch("subprocess.run", return_value=_answer("STALE")):
            result = invoke_ax_element("1", "click", **_SEND)

        assert not result.success
        assert result.failure is AxFailure.STALE
        assert "snapshot" in result.error

    def test_an_element_without_a_press_action_is_unsupported_and_nothing_was_sent(self) -> None:
        with patch("subprocess.run", return_value=_answer("UNSUPPORTED")):
            result = invoke_ax_element("1", "click", **_SEND)

        assert result.failure is AxFailure.UNSUPPORTED

    def test_an_answer_nobody_expects_is_unknown(self) -> None:
        with patch("subprocess.run", return_value=_answer("maybe")):
            result = invoke_ax_element("1", "click", **_SEND)

        assert result.failure is AxFailure.UNKNOWN

    def test_an_empty_answer_is_unknown(self) -> None:
        with patch("subprocess.run", return_value=_answer("")):
            result = invoke_ax_element("1", "click", **_SEND)

        assert result.failure is AxFailure.UNKNOWN
        assert result.error == "AX invoke failed"


class TestAxDispatchInvokeElement:
    @staticmethod
    def _macos_element() -> MagicMock:
        element = MagicMock()
        element.backend_key = "1"
        element.role = "AXButton"
        element.name = "Send"
        return element

    @staticmethod
    def _macos_backend() -> MagicMock:
        backend = MagicMock()
        type(backend).__name__ = "MacOSBackend"
        return backend

    def test_macos_passes_app_name(self) -> None:
        from myrm_agent_harness.toolkits.computer_use.perception.ax_dispatch import (
            invoke_element,
        )

        with patch("subprocess.run", return_value=_answer()) as mock_run:
            result = invoke_element(self._macos_backend(), self._macos_element(), "click", app_name="TextEdit")
            assert result.success
            script_arg = mock_run.call_args[0][0][2]
            assert "TextEdit" in script_arg

    def test_macos_no_app_name(self) -> None:
        from myrm_agent_harness.toolkits.computer_use.perception.ax_dispatch import (
            invoke_element,
        )

        with patch("subprocess.run", return_value=_answer()) as mock_run:
            result = invoke_element(self._macos_backend(), self._macos_element(), "click")
            assert result.success
            script_arg = mock_run.call_args[0][0][2]
            assert "frontmost" in script_arg

    def test_macos_passes_the_identity_of_the_element(self) -> None:
        from myrm_agent_harness.toolkits.computer_use.perception.ax_dispatch import (
            invoke_element,
        )

        with patch("subprocess.run", return_value=_answer()) as mock_run:
            invoke_element(self._macos_backend(), self._macos_element(), "click")

        assert mock_run.call_args[0][0][-2:] == ["AXButton", "Send"]
