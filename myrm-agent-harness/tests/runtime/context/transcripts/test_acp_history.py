"""What an ACP agent's replay of a session says.

The first test reads the replay a real qwen 0.28.6 sent when it loaded a session that read a file and ran a command; the
rest build the updates a short scripted session does not reach, in the form the protocol gives them.
"""

from __future__ import annotations

import json
from pathlib import Path

from myrm_agent_harness.runtime.context.transcripts.acp_history import canonical_turns
from myrm_agent_harness.runtime.context.transcripts.types import CanonicalTurnRole

FIXTURE = Path(__file__).parent / "fixtures" / "qwen_0_28_6_replay.json"


def _user(text: str, **extra: object) -> dict[str, object]:
    return {"sessionUpdate": "user_message_chunk", "content": {"type": "text", "text": text}, **extra}


def _agent(text: str) -> dict[str, object]:
    return {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": text}}


def _thought(text: str) -> dict[str, object]:
    return {"sessionUpdate": "agent_thought_chunk", "content": {"type": "text", "text": text}}


def _start(call_id: str, **fields: object) -> dict[str, object]:
    return {"sessionUpdate": "tool_call", "toolCallId": call_id, "status": "in_progress", **fields}


def _progress(call_id: str, **fields: object) -> dict[str, object]:
    return {"sessionUpdate": "tool_call_update", "toolCallId": call_id, **fields}


def _said(text: str) -> dict[str, object]:
    return {"type": "content", "content": {"type": "text", "text": text}}


def test_prompts_and_answers_with_no_tool_between_them_keep_the_order_they_were_replayed_in() -> None:
    turns = canonical_turns([_user("first"), _agent("one"), _user("second"), _agent("two")])

    assert [(turn.role, turn.content) for turn in turns] == [
        (CanonicalTurnRole.USER, "first"),
        (CanonicalTurnRole.ASSISTANT, "one"),
        (CanonicalTurnRole.USER, "second"),
        (CanonicalTurnRole.ASSISTANT, "two"),
    ]


def test_the_replay_a_real_qwen_sent_reads_as_the_conversation_it_had() -> None:
    turns = canonical_turns(json.loads(FIXTURE.read_text()))

    assert [(turn.role, turn.content) for turn in turns] == [
        (CanonicalTurnRole.USER, "please read the note"),
        (CanonicalTurnRole.ASSISTANT, "the note says hello"),
        (CanonicalTurnRole.USER, "and what did it say?"),
        (CanonicalTurnRole.ASSISTANT, "the note says hello"),
    ]
    read, shell = turns[1].tool_calls
    assert (read.tool_name, read.arguments, read.output, read.is_error) == (
        "read_file",
        {"file_path": "/Users/dev/project/note.txt"},
        "hello from the note\n",
        False,
    )
    assert shell.tool_name == "run_shell_command"
    assert shell.arguments["command"] == "echo ran > ran.txt"
    assert (shell.output or "").startswith("Command: echo ran > ran.txt")
    assert turns[0].timestamp == 1795949141.637


def test_the_chunks_of_one_message_are_one_message_and_a_tool_call_ends_it() -> None:
    updates = [_user("do "), _user("it"), _agent("first "), _agent("half"), _start("c1", title="x"), _agent("second")]

    turns = canonical_turns(updates)

    assert turns[0].content == "do it"
    assert turns[1].content == "first half\n\nsecond"


def test_thoughts_are_kept_apart_from_what_was_said() -> None:
    turns = canonical_turns([_user("q"), _thought("hmm, "), _thought("let me see"), _agent("a")])

    assert (turns[1].content, turns[1].thinking_trace) == ("a", "hmm, let me see")


def test_a_call_is_named_by_the_agent_then_its_meta_then_its_kind_then_its_title() -> None:
    updates = [
        _start("1", name="by_name", kind="read", title="t", _meta={"toolName": "by_meta"}),
        _start("2", kind="read", title="t", _meta={"toolName": "by_meta"}),
        _start("3", kind="read", title="t"),
        _start("4", title="a title"),
        _start("5"),
    ]

    (turn,) = canonical_turns(updates)

    assert [call.tool_name for call in turn.tool_calls] == ["by_name", "by_meta", "read", "a title", "tool"]


def test_the_updates_of_a_call_carry_its_output_and_its_failure() -> None:
    updates = [
        _start("c", title="run", rawInput={"command": "false"}),
        _progress("c", status="in_progress", content=[_said("partial")]),
        _progress("c", status="failed", content=[_said("boom")]),
    ]

    (turn,) = canonical_turns(updates)

    (call,) = turn.tool_calls
    assert (call.arguments, call.output, call.is_error) == ({"command": "false"}, "boom", True)


def test_a_call_with_no_text_content_shows_what_the_agent_kept_of_its_output() -> None:
    updates = [
        _start("a"),
        _progress("a", status="completed", rawOutput="plain output"),
        _start("b"),
        _progress("b", status="completed", rawOutput={"rows": 2}),
        _start("c"),
        _progress("c", status="completed", content=[{"type": "diff", "path": "a.py", "oldText": "x", "newText": "y"}]),
        _start("d"),
        _progress("d", status="completed", rawOutput={}),
    ]

    (turn,) = canonical_turns(updates)

    assert [call.output for call in turn.tool_calls] == ["plain output", '{"rows": 2}', "[diff] a.py", ""]


def test_an_image_in_a_prompt_stands_in_as_a_mark_and_other_blocks_are_left_out() -> None:
    updates = [
        _user("look "),
        {"sessionUpdate": "user_message_chunk", "content": {"type": "image", "data": "x", "mimeType": "image/png"}},
        {"sessionUpdate": "user_message_chunk", "content": {"type": "resource_link", "uri": "file:///x"}},
    ]

    (turn,) = canonical_turns(updates)

    assert turn.content == "look [image]"


def test_what_is_not_part_of_the_conversation_is_left_out() -> None:
    updates = [
        {"sessionUpdate": "available_commands_update", "availableCommands": []},
        {"sessionUpdate": "current_mode_update", "currentModeId": "yolo"},
        {"sessionUpdate": "plan", "entries": []},
        {"sessionUpdate": "a_kind_of_update_not_yet_invented"},
        _progress("never-started", status="completed"),
        {"no": "kind at all"},
        _user("   "),
        _user("kept"),
    ]

    turns = canonical_turns(updates)

    assert [turn.content for turn in turns] == ["kept"]


def test_an_agent_that_stamps_nothing_leaves_the_time_unknown() -> None:
    turns = canonical_turns([_user("q"), _agent("a")])

    assert [turn.timestamp for turn in turns] == [0.0, 0.0]


def test_a_large_output_is_cut_down_the_way_every_imported_output_is() -> None:
    updates = [_start("c", title="cat"), _progress("c", status="completed", rawOutput="y\n" * 5000)]

    (turn,) = canonical_turns(updates)

    (call,) = turn.tool_calls
    assert call.compacted is True
    assert call.original_size_bytes == 10_000
