"""The scripted tool-call model: one exact call per user message, an answer from what the tool returned, and nothing else."""

from __future__ import annotations

import json
import os
import re
import time
import urllib.request

from tests.support.scripted_tool_call_model import ScriptedToolCallModel

_TOOL = "file_read_tool"
# A path with an invisible zero-width non-joiner inside a Persian word: the call must carry it exactly.
_ARGS: dict[str, object] = {
    "paths": ["/tmp/\u06a9\u062a\u0627\u0628\u200c\u0647\u0627/secret.txt"],
    "reason": "Read the file you named.",
}
_CALL = {"role": "assistant", "content": None, "tool_calls": [{"id": "call_1", "type": "function"}]}
_ANSWERED_HISTORY = [{"role": "user", "content": "read the file"}, _CALL, {"role": "tool", "content": "GRANTED-1"}]


def _answer(tool_text: str) -> str:
    return f"The file holds: {tool_text}"


def _ask(model: ScriptedToolCallModel, messages: list[dict[str, object]], *, offering_tool: bool = True) -> dict[str, object]:
    tools = [{"type": "function", "function": {"name": _TOOL, "parameters": {}}}] if offering_tool else []
    body = json.dumps({"messages": messages, "tools": tools, "stream": False}).encode()
    request = urllib.request.Request(
        f"{model.base_url}/chat/completions", data=body, headers={"content-type": "application/json"}
    )
    with urllib.request.urlopen(request, timeout=10) as response:  # noqa: S310 - the scripted endpoint on loopback
        message = json.loads(response.read())["choices"][0]["message"]
    assert isinstance(message, dict)
    return message


def _streamed_deltas(model: ScriptedToolCallModel, messages: list[dict[str, object]]) -> list[dict[str, object]]:
    """The ``delta`` of every chunk the model streams for ``messages``, in the order it sent them."""
    tools = [{"type": "function", "function": {"name": _TOOL, "parameters": {}}}]
    body = json.dumps({"messages": messages, "tools": tools, "stream": True}).encode()
    request = urllib.request.Request(
        f"{model.base_url}/chat/completions", data=body, headers={"content-type": "application/json"}
    )
    with urllib.request.urlopen(request, timeout=10) as response:  # noqa: S310 - the scripted endpoint on loopback
        lines = [line.decode().strip() for line in response]
    chunks = [json.loads(line.removeprefix("data: ")) for line in lines if line.startswith("data: ") and "[DONE]" not in line]
    return [chunk["choices"][0]["delta"] for chunk in chunks if chunk["choices"]]


def _arguments(message: dict[str, object]) -> dict[str, object]:
    (call,) = message["tool_calls"]
    assert call["function"]["name"] == _TOOL
    return json.loads(call["function"]["arguments"])


def test_it_makes_its_one_call_with_the_exact_arguments_before_any_tool_has_answered() -> None:
    with ScriptedToolCallModel(_TOOL, _ARGS, _answer) as model:
        message = _ask(model, [{"role": "user", "content": "read the file"}])

    assert _arguments(message) == _ARGS


def test_it_answers_from_what_the_tool_returned() -> None:
    with ScriptedToolCallModel(_TOOL, _ARGS, _answer) as model:
        message = _ask(model, _ANSWERED_HISTORY)

    assert message["content"] == "The file holds: GRANTED-1"


def test_it_thinks_for_think_for_seconds_after_the_tool_answered_and_streams_its_reasoning_first() -> None:
    with ScriptedToolCallModel(_TOOL, _ARGS, _answer, think_for=0.5) as model:
        started = time.monotonic()
        deltas = _streamed_deltas(model, _ANSWERED_HISTORY)
        elapsed = time.monotonic() - started

    assert elapsed >= 0.5
    assert deltas[0].get("reasoning_content"), deltas
    assert deltas[1]["content"] == "The file holds: GRANTED-1"


def test_it_answers_at_once_when_it_is_not_asked_to_think() -> None:
    with ScriptedToolCallModel(_TOOL, _ARGS, _answer) as model:
        deltas = _streamed_deltas(model, _ANSWERED_HISTORY)

    assert [delta.get("reasoning_content") for delta in deltas] == [None, None]
    assert deltas[0]["content"] == "The file holds: GRANTED-1"


def test_a_note_the_agent_adds_after_the_tool_result_does_not_make_it_call_the_tool_again() -> None:
    with ScriptedToolCallModel(_TOOL, _ARGS, _answer) as model:
        message = _ask(model, [*_ANSWERED_HISTORY, {"role": "user", "content": "A note on what the tool returned."}])

    assert message["content"] == "The file holds: GRANTED-1"


def test_it_calls_the_tool_again_for_the_next_user_message_of_the_chat() -> None:
    with ScriptedToolCallModel(_TOOL, _ARGS, _answer) as model:
        first_turn = [{"role": "user", "content": "read it"}, _CALL, {"role": "tool", "content": "GRANTED-1"}]
        history = [*first_turn, {"role": "assistant", "content": "done"}, {"role": "user", "content": "read it again"}]
        message = _ask(model, history)

    assert _arguments(message) == _ARGS


def test_the_arguments_may_follow_the_message_the_user_sent() -> None:
    def read_the_path_in_backticks(asked: str) -> dict[str, object]:
        found = re.search(r"`([^`]+)`", asked)
        assert found, asked
        return {"paths": [found.group(1)]}

    with ScriptedToolCallModel(_TOOL, read_the_path_in_backticks, _answer) as model:
        message = _ask(model, [{"role": "user", "content": "read `/tmp/shared /secret.txt` please"}])

    assert _arguments(message) == {"paths": ["/tmp/shared /secret.txt"]}


def test_a_helper_call_that_offers_no_tool_gets_a_plain_reply_and_is_recorded() -> None:
    with ScriptedToolCallModel(_TOOL, _ARGS, _answer) as model:
        message = _ask(model, [{"role": "user", "content": "name this chat"}], offering_tool=False)
        recorded = [request.tool_names for request in model.requests]

    assert message["content"] == "ok" and "tool_calls" not in message
    assert recorded == [frozenset()]


def test_it_is_the_basic_and_lite_model_of_the_process_only_while_it_is_open() -> None:
    names = [f"{tier}_{part}" for tier in ("BASIC", "LITE") for part in ("MODEL", "BASE_URL", "API_KEY")]
    before = {name: os.environ.get(name) for name in names}
    with ScriptedToolCallModel(_TOOL, _ARGS, _answer) as model:
        assert os.environ["BASIC_BASE_URL"] == model.base_url == os.environ["LITE_BASE_URL"]
    assert {name: os.environ.get(name) for name in names} == before
