"""What a Codex thread says, read from the turns its app server returns.

The first test reads a thread a real Codex 0.172.0 wrote; the rest build the item kinds a short scripted session does not
reach, in the shape the server's schema gives them.
"""

from __future__ import annotations

import json
from pathlib import Path

from myrm_agent_harness.runtime.context.transcripts.codex_items import canonical_turns, title_of_thread
from myrm_agent_harness.runtime.context.transcripts.types import CanonicalTurnRole

FIXTURE = Path(__file__).parent / "fixtures" / "codex_0_172_0_thread.json"


def _turn(*items: object, started: int = 100) -> dict[str, object]:
    return {"id": "turn-1", "items": list(items), "itemsView": "full", "status": "completed", "startedAt": started}


def _user(*parts: dict[str, object]) -> dict[str, object]:
    return {"type": "userMessage", "id": "u", "content": list(parts)}


def _text(text: str) -> dict[str, object]:
    return {"type": "text", "text": text, "text_elements": []}


def _agent(text: str) -> dict[str, object]:
    return {"type": "agentMessage", "id": "a", "text": text, "phase": None}


def test_a_thread_a_real_codex_wrote_reads_as_its_prompt_and_its_answer() -> None:
    saved = json.loads(FIXTURE.read_text())

    turns = canonical_turns(saved["turns"])

    assert [turn.role for turn in turns] == [CanonicalTurnRole.USER, CanonicalTurnRole.ASSISTANT]
    prompt, answer = turns
    assert prompt.content == "read the note please"
    assert prompt.timestamp == 1795948123.399
    assert answer.content == "The note says hello."
    (call,) = answer.tool_calls
    assert (call.call_id, call.tool_name, call.output, call.exit_code, call.is_error) == (
        "call_0",
        "exec_command",
        "hello from the note\n",
        0,
        False,
    )
    assert call.arguments == {"command": "/bin/zsh -lc 'cat note.txt'", "cwd": "/Users/dev/project"}
    assert title_of_thread(saved["thread"], turns) == "read the note please"


def test_an_agent_message_and_a_plan_are_what_the_agent_said() -> None:
    turns = canonical_turns([_turn(_user(_text("go")), _agent("first"), {"type": "plan", "id": "p", "text": "step 1"})])

    assert turns[1].content == "first\n\nstep 1"


def test_a_summary_of_the_thinking_is_kept_and_the_raw_content_only_when_there_is_none() -> None:
    summarized = {"type": "reasoning", "id": "r", "summary": ["weighing two ways"], "content": ["raw"]}
    raw_only = {"type": "reasoning", "id": "r2", "summary": [], "content": ["raw thoughts"]}

    (with_summary,) = canonical_turns([_turn(summarized)])
    (without,) = canonical_turns([_turn(raw_only)])

    assert with_summary.thinking_trace == "weighing two ways"
    assert without.thinking_trace == "raw thoughts"


def test_a_failed_command_is_an_error_with_the_code_it_exited_with() -> None:
    command = {
        "type": "commandExecution",
        "id": "c",
        "command": "false",
        "cwd": "/w",
        "status": "completed",
        "exitCode": 2,
        "aggregatedOutput": "boom",
    }
    declined = {**command, "id": "d", "status": "declined", "exitCode": None, "aggregatedOutput": ""}

    (turn,) = canonical_turns([_turn(command, declined)])

    failed, refused = turn.tool_calls
    assert (failed.exit_code, failed.is_error, failed.output) == (2, True, "boom")
    assert (refused.exit_code, refused.is_error) == (0, True)


def test_a_file_change_names_what_it_touched_and_carries_its_diff_as_output() -> None:
    change = {
        "type": "fileChange",
        "id": "f",
        "status": "completed",
        "changes": [
            {"path": "a.txt", "kind": {"type": "add"}, "diff": "+one"},
            {"path": "b.txt", "kind": {"type": "update", "move_path": None}, "diff": "-x\n+y"},
        ],
    }

    (turn,) = canonical_turns([_turn(change)])

    (call,) = turn.tool_calls
    assert call.tool_name == "apply_patch"
    assert call.arguments == {"changes": [{"path": "a.txt", "kind": "add"}, {"path": "b.txt", "kind": "update"}]}
    assert call.output == "+one\n-x\n+y"
    assert call.is_error is False


def test_an_mcp_call_is_named_by_its_server_and_tool_and_answers_in_text() -> None:
    answered = {
        "type": "mcpToolCall",
        "id": "m1",
        "server": "docs",
        "tool": "search",
        "status": "completed",
        "arguments": {"q": "x"},
        "result": {"content": [{"type": "text", "text": "found it"}], "structuredContent": None},
        "error": None,
    }
    structured = {**answered, "id": "m2", "result": {"content": [], "structuredContent": {"n": 3}}}
    failed = {**answered, "id": "m3", "status": "failed", "result": None, "error": {"message": "no access"}}

    (turn,) = canonical_turns([_turn(answered, structured, failed)])

    plain, from_structure, broken = turn.tool_calls
    assert plain.tool_name == "mcp__docs__search"
    assert plain.arguments == {"q": "x"}
    assert (plain.output, plain.is_error) == ("found it", False)
    assert from_structure.output == '{"n": 3}'
    assert (broken.output, broken.is_error) == ("no access", True)


def test_a_dynamic_tool_is_named_with_its_namespace_and_a_failure_is_an_error() -> None:
    call = {
        "type": "dynamicToolCall",
        "id": "d",
        "namespace": "host",
        "tool": "lookup",
        "arguments": "plain text arguments",
        "status": "completed",
        "success": False,
        "contentItems": [{"type": "inputText", "text": "denied"}, {"type": "inputImage", "imageUrl": "x"}],
    }

    (turn,) = canonical_turns([_turn(call)])

    (mapped,) = turn.tool_calls
    assert mapped.tool_name == "host.lookup"
    assert mapped.arguments == {"value": "plain text arguments"}
    assert (mapped.output, mapped.is_error) == ("denied", True)


def test_a_web_search_keeps_its_query() -> None:
    (turn,) = canonical_turns([_turn({"type": "webSearch", "id": "w", "query": "codex sessions", "action": None})])

    assert [(call.tool_name, call.arguments) for call in turn.tool_calls] == [
        ("web_search", {"query": "codex sessions"})
    ]


def test_an_image_or_a_recording_in_a_prompt_stands_in_as_a_mark() -> None:
    prompt = _user(
        _text("look at this"),
        {"type": "localImage", "path": "/tmp/a.png"},
        {"type": "audio"},
        {"type": "skill", "name": "x", "path": "/s"},
    )

    (turn,) = canonical_turns([_turn(prompt)])

    assert turn.content == "look at this\n[image]\n[audio]"


def test_a_message_of_nothing_a_person_wrote_is_not_a_prompt() -> None:
    assert canonical_turns([_turn(_user({"type": "skill", "name": "x", "path": "/s"}), _user(_text("  ")))]) == []


def test_a_message_sent_while_the_agent_works_splits_its_work_in_order() -> None:
    turns = canonical_turns(
        [_turn(_user(_text("start")), _agent("working"), _user(_text("also this")), _agent("done both"))]
    )

    assert [(turn.role, turn.content) for turn in turns] == [
        (CanonicalTurnRole.USER, "start"),
        (CanonicalTurnRole.ASSISTANT, "working"),
        (CanonicalTurnRole.USER, "also this"),
        (CanonicalTurnRole.ASSISTANT, "done both"),
    ]


def test_every_turn_of_the_thread_follows_the_one_before() -> None:
    turns = canonical_turns(
        [_turn(_user(_text("one")), _agent("a1"), started=10), _turn(_user(_text("two")), _agent("a2"), started=20)]
    )

    assert [turn.content for turn in turns] == ["one", "a1", "two", "a2"]
    assert [turn.turn_id for turn in turns] == ["codex_u_0", "codex_a_1", "codex_u_2", "codex_a_3"]


def test_an_item_stamps_the_turn_and_the_turn_stamps_an_item_with_none() -> None:
    stamped = {**_agent("late"), "startedAtMs": 150_500}

    turns = canonical_turns([_turn(_user(_text("p")), stamped, _agent("unstamped"), started=100)])

    assert [turn.timestamp for turn in turns] == [100.0, 150.5]


def test_what_the_server_does_not_describe_is_left_out_rather_than_failing() -> None:
    items = [
        "not an object",
        None,
        {"type": "hookPrompt", "id": "h", "fragments": []},
        {"type": "contextCompaction", "id": "c"},
        {"type": "somethingNewer", "id": "n"},
        _user(_text("kept")),
    ]
    odd_turns: list[dict[str, object]] = [{"id": "no-items"}, {"id": "bad", "items": "nope"}, _turn(*items)]

    turns = canonical_turns(odd_turns)

    assert [turn.content for turn in turns] == ["kept"]


def test_a_large_output_is_cut_down_the_way_every_imported_output_is() -> None:
    command = {
        "type": "commandExecution",
        "id": "c",
        "command": "yes",
        "cwd": "/w",
        "status": "completed",
        "exitCode": 0,
        "aggregatedOutput": "y\n" * 5000,
    }

    (turn,) = canonical_turns([_turn(command)])

    (call,) = turn.tool_calls
    assert call.compacted is True
    assert call.original_size_bytes == 10_000
    assert call.output is not None
    assert len(call.output) < 2048


def test_a_thread_is_titled_by_its_name_then_its_first_prompt_then_its_preview() -> None:
    prompted = canonical_turns([_turn(_user(_text("  first line\nsecond")))])

    assert title_of_thread({"name": "  My   thread "}, prompted) == "My thread"
    assert title_of_thread({"name": None, "preview": "from preview"}, prompted) == "first line"
    assert title_of_thread({"name": None, "preview": "from preview"}, []) == "from preview"
    assert title_of_thread({}, []) == ""
