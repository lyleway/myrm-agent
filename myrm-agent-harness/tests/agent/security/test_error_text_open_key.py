"""A tool error whose text stops inside a private key keeps the hint, the diagnostics and the suggestions behind it.

The text of an error can end inside a key (an exception that quotes the first lines of one, a command that was stopped
while it printed one). A header with no end marker is masked to the end of the text, and the error that reaches the
model is one text of several pieces, masked again as a whole: the key would take the hint, the diagnostics and the
recovery suggestions with it. Each piece closes the key it ends inside, so only the key is lost.
"""

from __future__ import annotations

import pytest

from myrm_agent_harness.agent.middlewares.tooling._tool_helpers import format_tool_error
from myrm_agent_harness.toolkits.browser.exceptions import BrowserError
from myrm_agent_harness.utils.errors import ToolError, format_error_message
from tests.support.fake_secrets import key_body_lines

_HEADER = "-----BEGIN OPENSSH PRIVATE KEY-----"
_BODY = key_body_lines(12 * 64, 64, seed=11)
_OPEN_KEY = "\n".join([_HEADER, *_BODY[:6]])


def _shows_key_body(shown: str) -> bool:
    return any(line[:24] in shown for line in _BODY)


def _tool_error() -> ToolError:
    return ToolError(
        message=f"Command failed: {_OPEN_KEY}",
        user_hint="Check the file path",
        diagnostic_info={"exit_code": 3},
        recovery_suggestions=["Retry with a smaller file"],
    )


class TestToolError:
    def test_the_hint_the_diagnostics_and_the_suggestions_stay_behind_a_message_that_ends_in_a_key(self) -> None:
        shown = format_tool_error(_tool_error(), "bash")

        assert "Hint: Check the file path" in shown
        assert " - exit_code: 3" in shown
        assert "1. Retry with a smaller file" in shown
        assert not _shows_key_body(shown)

    def test_the_key_of_the_message_is_closed_by_its_own_end_marker(self) -> None:
        shown = format_tool_error(_tool_error(), "bash")

        assert f"{_HEADER}\n...redacted...\n-----END OPENSSH PRIVATE KEY-----" in shown

    def test_what_the_model_reads_as_the_exception_text_is_closed_as_well(self) -> None:
        assert str(_tool_error()).endswith("-----END OPENSSH PRIVATE KEY-----")

    def test_a_hint_that_ends_in_a_key_does_not_take_the_diagnostics(self) -> None:
        error = ToolError(
            message="Command failed",
            user_hint=f"The command printed {_OPEN_KEY}",
            diagnostic_info={"exit_code": 3},
            recovery_suggestions=["Retry with a smaller file"],
        )

        shown = format_tool_error(error, "bash")

        assert " - exit_code: 3" in shown
        assert "1. Retry with a smaller file" in shown
        assert not _shows_key_body(shown)

    def test_a_diagnostic_value_that_ends_in_a_key_does_not_take_the_next_lines(self) -> None:
        error = ToolError(
            message="Command failed",
            diagnostic_info={"last_output": _OPEN_KEY, "exit_code": 3},
            recovery_suggestions=["Retry with a smaller file"],
        )

        shown = format_tool_error(error, "bash")

        assert " - exit_code: 3" in shown
        assert "1. Retry with a smaller file" in shown
        assert not _shows_key_body(shown)

    def test_a_suggestion_that_ends_in_a_key_does_not_take_the_next_suggestion(self) -> None:
        error = ToolError(
            message="Command failed",
            recovery_suggestions=[f"Do not print {_OPEN_KEY}", "Retry with a smaller file"],
        )

        shown = format_tool_error(error, "bash")

        assert "2. Retry with a smaller file" in shown
        assert not _shows_key_body(shown)


class TestExceptionWithoutFormatForLlm:
    def test_the_hint_stays_behind_an_exception_text_that_ends_in_a_key(self) -> None:
        class HintedError(RuntimeError):
            user_hint = "Check the file path"

        shown = format_tool_error(HintedError(_OPEN_KEY), "bash")

        assert shown.startswith("bash execution failed: ")
        assert shown.endswith("\n\nHint: Check the file path")
        assert not _shows_key_body(shown)

    def test_a_hint_that_ends_in_a_key_is_closed_too(self) -> None:
        class HintedError(RuntimeError):
            user_hint = _OPEN_KEY

        shown = format_tool_error(HintedError("boom"), "bash")

        assert shown.endswith("-----END OPENSSH PRIVATE KEY-----")
        assert not _shows_key_body(shown)


class TestBrowserError:
    def test_the_context_the_diagnostics_and_the_suggestions_stay_behind_a_message_that_ends_in_a_key(self) -> None:
        error = BrowserError(
            f"Page said: {_OPEN_KEY}",
            context={"url": "https://example.com/page"},
            diagnostic_info={"status": 500},
            recovery_suggestions=["Reload the page"],
        )

        shown = format_tool_error(error, "browser_click")

        assert "url: https://example.com/page" in shown
        assert "status: 500" in shown
        assert "1. Reload the page" in shown
        assert not _shows_key_body(shown)


class TestFormatErrorMessage:
    @pytest.mark.parametrize("context", ["", "while reading the key"])
    def test_the_stack_trace_stays_behind_a_message_that_ends_in_a_key(self, context: str) -> None:
        try:
            raise RuntimeError(_OPEN_KEY)
        except RuntimeError as exc:
            shown = format_error_message(exc, context, include_traceback=True)

        trace = shown.split("Stack trace:\n", 1)[1]
        assert "RuntimeError" in trace
        assert not _shows_key_body(shown)
