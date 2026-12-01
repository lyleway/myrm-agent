"""Unit tests for the stored-message check and the result accessor of the live flow."""

from __future__ import annotations

import pytest

from e2e_live_flows._flow_base import part_of
from e2e_live_flows.browser_takeover_live_api import (
    assert_resume_ran_on_the_interrupted_unit,
)

_UNKNOWN_TOOL_STEP = {
    "step_key": "browser_ask_human_tool_tool_error",
    "tool_name": "browser_ask_human_tool",
    "status": "error",
    "error": "Error: 'browser_ask_human_tool' is not a valid tool. Please retry.",
}


def test_an_unknown_tool_answer_in_the_steps_of_a_message_fails_the_flow() -> None:
    messages = [
        {"role": "user", "content": "go"},
        {
            "role": "assistant",
            "content": "DONE",
            "metadata": {"progressSteps": [_UNKNOWN_TOOL_STEP]},
        },
    ]

    with pytest.raises(AssertionError, match="chat c-1 says a tool is not valid"):
        assert_resume_ran_on_the_interrupted_unit(messages, "c-1")


def test_a_resume_answered_on_the_unit_that_has_the_tool_passes() -> None:
    messages = [
        {
            "role": "assistant",
            "content": "",
            "metadata": {"progressSteps": [{"tool_name": "browser_ask_human_tool"}]},
        },
        {
            "role": "assistant",
            "content": "DONE",
            "metadata": {"progressSteps": [{"step_key": "analyzing_query"}]},
        },
    ]

    assert_resume_ran_on_the_interrupted_unit(messages, "c-1")


def test_a_chat_without_messages_passes() -> None:
    assert_resume_ran_on_the_interrupted_unit([], "c-1")


def test_a_part_the_step_did_not_report_is_empty() -> None:
    result: dict[str, object] = {"started": {"chatId": "c-1"}, "submit": None}

    assert part_of(result, "started") == {"chatId": "c-1"}
    assert part_of(result, "submit") == {}
    assert part_of(result, "missing") == {}
