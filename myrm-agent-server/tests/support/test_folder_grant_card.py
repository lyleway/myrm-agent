"""What the folder grant helpers read back from the history a scripted model was given (the tool's answer and the call it answered)
and the file a scripted read takes from the user's words."""

from __future__ import annotations

import json
import urllib.request

import pytest

from tests.support.folder_grant_card import (
    READ_REASON,
    model_that_reads,
    read_the_path_named_in,
    the_call_the_tool_ran,
    what_the_read_returned,
)

_TOOL = "file_read_tool"
_MODELS_CALL: dict[str, object] = {"paths": ["/tmp/books/secret.txt"], "reason": "Read the file you named."}
_EDITED_CALL: dict[str, object] = {"paths": ["/tmp/books/secret.txt"], "reason": "Read the secret."}
_REFUSAL = "Error reading /tmp/books/secret.txt: Path traversal detected"


def _ask(base_url: str, messages: list[dict[str, object]], *, offering_tool: bool = True) -> None:
    tools = [{"type": "function", "function": {"name": _TOOL, "parameters": {}}}] if offering_tool else []
    body = json.dumps({"messages": messages, "tools": tools, "stream": False}).encode()
    request = urllib.request.Request(f"{base_url}/chat/completions", data=body, headers={"content-type": "application/json"})
    with urllib.request.urlopen(request, timeout=10) as response:  # noqa: S310 - the scripted endpoint on loopback
        response.read()


def _history_of_a_call(arguments: dict[str, object], tool_text: str) -> list[dict[str, object]]:
    call = {"id": "call_1", "type": "function", "function": {"name": _TOOL, "arguments": json.dumps(arguments)}}
    return [
        {"role": "user", "content": "read the file"},
        {"role": "assistant", "content": None, "tool_calls": [call]},
        {"role": "tool", "tool_call_id": "call_1", "content": tool_text},
    ]


def test_the_call_the_tool_ran_is_the_one_in_the_history_not_the_one_the_model_made() -> None:
    with model_that_reads(_MODELS_CALL) as model:
        _ask(model.base_url, _history_of_a_call(_EDITED_CALL, _REFUSAL))

        assert the_call_the_tool_ran(model) == _EDITED_CALL
        assert what_the_read_returned(model) == _REFUSAL


def test_a_helper_call_after_the_agents_last_request_does_not_hide_what_the_tool_answered() -> None:
    with model_that_reads(_MODELS_CALL) as model:
        _ask(model.base_url, _history_of_a_call(_MODELS_CALL, "GRANTED-1"))
        _ask(model.base_url, [{"role": "user", "content": "name this chat"}], offering_tool=False)

        assert what_the_read_returned(model) == "GRANTED-1"
        assert the_call_the_tool_ran(model) == _MODELS_CALL


def test_the_helpers_refuse_to_answer_before_the_tool_has_answered() -> None:
    with model_that_reads(_MODELS_CALL) as model:
        _ask(model.base_url, [{"role": "user", "content": "read the file"}])

        with pytest.raises(AssertionError, match="never given the tool's answer"):
            what_the_read_returned(model)
        with pytest.raises(AssertionError, match="never given the tool's answer"):
            the_call_the_tool_ran(model)


def test_a_history_with_an_answer_but_no_call_has_no_arguments_to_read() -> None:
    with model_that_reads(_MODELS_CALL) as model:
        _ask(model.base_url, [{"role": "user", "content": "read the file"}, {"role": "tool", "content": "GRANTED-1"}])

        with pytest.raises(AssertionError, match="holds no tool call"):
            the_call_the_tool_ran(model)


def test_the_file_read_is_the_one_the_user_names_after_the_notes_merged_in_front_of_the_question() -> None:
    notes = "<widget_capability>\nUse CSS variables: `var(--widget-bg)`, `var(--widget-text)`\n</widget_capability>"
    asked = f"{notes}\n\nRead the file at this exact path with the file read tool: `/tmp/books/secret.txt`"

    assert read_the_path_named_in(asked) == {"paths": ["/tmp/books/secret.txt"], "reason": READ_REASON}


def test_a_request_that_names_no_file_between_backticks_is_refused() -> None:
    with pytest.raises(AssertionError, match="names no file between backticks"):
        read_the_path_named_in("Read the secret file.")
