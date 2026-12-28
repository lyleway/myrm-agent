"""The Claude Code session parser on the real file format.

``fixtures/claude_code_2_1_330_session.jsonl`` is a session the real ``claude`` 2.1.330 wrote (two prompts, each answered
with a tool call), with its paths replaced and its large bookkeeping entries shortened: every entry type, field name and
``uuid`` link is the one Claude Code wrote. The other tests change one thing about that shape at a time.
"""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from myrm_agent_harness.runtime.context.transcripts import CanonicalTurnRole, ClaudeTranscriptParser
from myrm_agent_harness.runtime.context.transcripts.claude_entries import (
    active_chain,
    clean_prompt,
    message_of,
    parse_timestamp,
)

FIXTURE = Path(__file__).parent / "fixtures" / "claude_code_2_1_330_session.jsonl"


def _entry(kind: str, uuid: str, parent: str | None, content: object, **extra: object) -> dict[str, object]:
    role = "assistant" if kind == "assistant" else "user"
    return {
        "type": kind,
        "uuid": uuid,
        "parentUuid": parent,
        "isSidechain": False,
        "timestamp": "2026-11-29T10:11:41.092Z",
        "cwd": "/Users/dev/project",
        "message": {"role": role, "content": content},
        **extra,
    }


def _parse(*entries: dict[str, object] | str, sandbox_root: str | None = None) -> object:
    lines = [entry if isinstance(entry, str) else json.dumps(entry) for entry in entries]
    return ClaudeTranscriptParser(sandbox_root=sandbox_root).parse_stream(io.StringIO("\n".join(lines)), "session-1")


def test_a_real_session_file_is_the_conversation_the_person_had() -> None:
    result = ClaudeTranscriptParser(sandbox_root=None).parse_file(FIXTURE)

    assert result.session_id == FIXTURE.stem
    assert result.source_platform == "claude_code"
    assert result.title == "read the note"
    assert result.detected_workspace_hint == "/Users/dev/project"
    assert [turn.role for turn in result.turns] == [
        CanonicalTurnRole.USER,
        CanonicalTurnRole.ASSISTANT,
        CanonicalTurnRole.USER,
        CanonicalTurnRole.ASSISTANT,
    ]
    assert [turn.content for turn in result.turns[::2]] == ["read the note", "and what was the note about?"]
    answer = result.turns[1]
    assert answer.content == "Let me look at the note.\n\nThe note says: hello from the note."
    (call,) = answer.tool_calls
    assert (call.tool_name, call.arguments) == ("Read", {"file_path": "/Users/dev/project/note.txt"})
    assert call.output is not None
    assert "hello from the note" in call.output
    assert result.total_tool_calls == 2
    assert 0 < result.created_at < result.updated_at


def test_paths_move_into_a_sandbox_only_when_asked_to() -> None:
    sandboxed = ClaudeTranscriptParser().parse_file(FIXTURE)

    (call,) = sandboxed.turns[1].tool_calls
    assert call.arguments == {"file_path": "/workspace/note.txt"}


def test_what_a_tool_printed_moves_into_the_sandbox_with_the_paths_the_agent_named() -> None:
    result = _parse(
        _entry("user", "u1", None, "list it"),
        _entry("assistant", "a1", "u1", [{"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "ls"}}]),
        _entry(
            "user", "u2", "a1", [{"type": "tool_result", "tool_use_id": "t1", "content": "/Users/dev/project/src/a.py"}]
        ),
        _entry("assistant", "a2", "u2", [{"type": "text", "text": "done"}]),
        sandbox_root="/workspace",
    )

    (call,) = result.turns[1].tool_calls
    assert call.output == "/workspace/src/a.py"


def test_the_folder_a_session_started_in_is_the_one_it_is_said_to_have_run_in() -> None:
    result = _parse(
        _entry("user", "u1", None, "question"),
        _entry("assistant", "a1", "u1", [{"type": "text", "text": "answer"}], cwd="/Users/dev/project/sub"),
    )

    assert result.detected_workspace_hint == "/Users/dev/project"


def test_a_folder_that_is_not_an_absolute_path_is_not_a_folder_the_session_ran_in() -> None:
    result = _parse(
        _entry("user", "u1", None, "question", cwd="relative/dir"),
        _entry("assistant", "a1", "u1", "ok", cwd="../elsewhere"),
    )

    assert result.detected_workspace_hint is None


def test_what_a_tool_printed_is_held_only_up_to_a_bound_while_a_session_is_read() -> None:
    printed = {"type": "tool_result", "tool_use_id": "t1", "content": "x" * 200_000}

    message = message_of(_entry("user", "u1", None, [printed]))

    assert message is not None
    assert 0 < len(message.tool_results[0].output) < 200_000


def test_the_branch_a_resumed_session_continues_is_the_one_kept() -> None:
    result = _parse(
        _entry("user", "u1", None, "first question"),
        _entry("assistant", "a1", "u1", [{"type": "text", "text": "answer on the abandoned branch"}]),
        _entry("assistant", "a2", "u1", [{"type": "text", "text": "answer after the rewind"}]),
    )

    assert [turn.content for turn in result.turns] == ["first question", "answer after the rewind"]


def test_what_sits_between_two_messages_does_not_cut_the_branch() -> None:
    result = _parse(
        _entry("user", "u1", None, "question"),
        {"type": "attachment", "uuid": "x1", "parentUuid": "u1", "attachment": {"type": "date"}},
        _entry("assistant", "a1", "x1", [{"type": "text", "text": "answer"}]),
    )

    assert [turn.content for turn in result.turns] == ["question", "answer"]


def test_a_sub_agents_own_conversation_is_not_part_of_the_session() -> None:
    result = _parse(
        _entry("user", "u1", None, "question"),
        _entry("assistant", "a1", "u1", [{"type": "text", "text": "answer"}]),
        _entry("user", "s1", None, "the sub-agent's brief", isSidechain=True),
        _entry("assistant", "s2", "s1", [{"type": "text", "text": "the sub-agent's report"}], isSidechain=True),
    )

    assert [turn.content for turn in result.turns] == ["question", "answer"]


def test_a_compaction_boundary_keeps_the_conversation_before_it() -> None:
    result = _parse(
        _entry("user", "u1", None, "before the compaction"),
        _entry("assistant", "a1", "u1", [{"type": "text", "text": "answered before"}]),
        {"type": "system", "subtype": "compact_boundary", "uuid": "c1", "parentUuid": None, "logicalParentUuid": "a1"},
        _entry("user", "u2", "c1", "after the compaction"),
        _entry("assistant", "a2", "u2", [{"type": "text", "text": "answered after"}]),
    )

    assert [turn.content for turn in result.turns] == [
        "before the compaction",
        "answered before",
        "after the compaction",
        "answered after",
    ]


def test_notes_the_tool_adds_to_a_prompt_are_not_the_persons_words() -> None:
    result = _parse(
        _entry("user", "u0", None, "caveat the tool wrote for the model", isMeta=True),
        _entry("user", "u1", "u0", "do it <system-reminder>use the tool</system-reminder>"),
        _entry("user", "u2", "u1", [{"type": "text", "text": "look at this"}, {"type": "image", "source": {}}]),
    )

    assert [turn.content for turn in result.turns] == ["do it", "look at this\n\n[image]"]


def test_thinking_and_a_failed_tool_call_are_kept_with_the_turn_they_belong_to() -> None:
    result = _parse(
        _entry("user", "u1", None, "run it"),
        _entry("assistant", "a1", "u1", [{"type": "thinking", "thinking": "plan first"}]),
        _entry(
            "assistant", "a2", "a1", [{"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "false"}}]
        ),
        _entry(
            "user",
            "u2",
            "a2",
            [
                {
                    "type": "tool_result",
                    "tool_use_id": "t1",
                    "content": [{"type": "text", "text": "exit 1"}],
                    "is_error": True,
                }
            ],
        ),
        _entry("assistant", "a3", "u2", [{"type": "text", "text": "it failed"}]),
    )

    assert [turn.role for turn in result.turns] == [CanonicalTurnRole.USER, CanonicalTurnRole.ASSISTANT]
    answer = result.turns[1]
    assert (answer.content, answer.thinking_trace) == ("it failed", "plan first")
    (call,) = answer.tool_calls
    assert (call.tool_name, call.output, call.is_error) == ("Bash", "exit 1", True)


def test_a_tool_result_nobody_asked_for_is_dropped_and_a_call_without_one_has_no_output() -> None:
    result = _parse(
        _entry("user", "u1", None, "go"),
        _entry("assistant", "a1", "u1", [{"type": "tool_use", "id": "t1", "name": "Read", "input": "not-an-object"}]),
        _entry("user", "u2", "a1", [{"type": "tool_result", "tool_use_id": "unknown", "content": "stray"}]),
    )

    (call,) = result.turns[1].tool_calls
    assert (call.arguments, call.output, call.is_error) == ({}, None, False)


def test_a_file_without_links_is_read_in_the_order_it_was_written() -> None:
    result = _parse(
        {"type": "user", "message": {"role": "user", "content": "one"}},
        {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "two"}]}},
    )

    assert [turn.content for turn in result.turns] == ["one", "two"]


def test_what_is_not_an_entry_is_skipped_and_nothing_raises() -> None:
    result = _parse("", "{broken", json.dumps([1, 2]), json.dumps({"type": "user", "message": "not an object"}))

    assert result.turns == []
    assert result.title == ""
    assert (result.created_at, result.updated_at) == (0.0, 0.0)


def test_a_title_is_the_first_line_of_the_first_prompt_on_one_line() -> None:
    long_line = "word " * 40
    result = _parse(_entry("user", "u1", None, f"\n\n  {long_line}\nsecond line"))

    assert result.title == long_line.strip()[:80]


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("2026-11-29T10:11:41.092Z", 1795947101.092),
        ("2026-11-29T10:11:41+00:00", 1795947101.0),
        ("2026-11-29T10:11:41", 1795947101.0),
        (1700000000, 1700000000.0),
        ("not a time", 0.0),
        ("9999-12-31T23:59:59-08:00", 0.0),
        ("", 0.0),
        (None, 0.0),
        (True, 0.0),
    ],
)
def test_the_time_of_an_entry_is_epoch_seconds(value: object, expected: float) -> None:
    assert parse_timestamp(value) == expected


def test_reminders_are_cut_from_a_prompt_wherever_they_sit() -> None:
    assert clean_prompt("a <system-reminder>x\ny</system-reminder> b <system-reminder>z</system-reminder>") == "a  b"


def test_a_link_loop_ends_the_walk() -> None:
    assert active_chain({"a": "b", "b": "a"}, "a") == {"a", "b"}
    assert active_chain({"a": None}, "missing") is None
    assert active_chain({}, None) is None
