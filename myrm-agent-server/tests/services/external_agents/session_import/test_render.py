"""A saved conversation as the messages of a chat: what is kept, how it reads, and when each message was sent."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from myrm_agent_harness.api import CanonicalTranscriptTurn, CanonicalTurnRole

from app.services.external_agents.session_import.render import RenderedMessage, render_messages
from tests.support.session_import_kit import call, turn

USER = CanonicalTurnRole.USER
ASSISTANT = CanonicalTurnRole.ASSISTANT
NOW = datetime(2026, 11, 29, 12, 0, tzinfo=UTC)
T0 = datetime(2026, 11, 1, 9, 0, tzinfo=UTC)


def _render(*turns: CanonicalTranscriptTurn, created_at: float = 0.0) -> list[RenderedMessage]:
    return render_messages(list(turns), created_at=created_at, now=NOW)


def _contents(messages: list[RenderedMessage]) -> list[tuple[str, str]]:
    return [(message.role, message.content) for message in messages]


class TestWhatIsKept:
    def test_prompts_and_answers_keep_their_speakers_in_order(self) -> None:
        messages = _render(turn(USER, "fix the build"), turn(ASSISTANT, "done"), turn(USER, "thanks"))

        assert _contents(messages) == [("user", "fix the build"), ("assistant", "done"), ("user", "thanks")]

    def test_consecutive_turns_of_one_speaker_are_one_message(self) -> None:
        messages = _render(turn(USER, "a"), turn(ASSISTANT, "first"), turn(ASSISTANT, "second"), turn(USER, "b"))

        assert _contents(messages) == [("user", "a"), ("assistant", "first\n\nsecond"), ("user", "b")]

    def test_a_turn_with_nothing_in_it_is_not_a_message_and_does_not_split_its_neighbours(self) -> None:
        messages = _render(turn(ASSISTANT, "first"), turn(ASSISTANT, "   "), turn(ASSISTANT, "second"))

        assert _contents(messages) == [("assistant", "first\n\nsecond")]

    def test_system_turns_are_left_out(self) -> None:
        messages = _render(turn(CanonicalTurnRole.SYSTEM, "caveat"), turn(USER, "hello"))

        assert _contents(messages) == [("user", "hello")]

    def test_nothing_to_show_gives_no_messages(self) -> None:
        assert _render() == []
        assert _render(turn(ASSISTANT, ""), turn(CanonicalTurnRole.SYSTEM, "x")) == []

    def test_the_reasoning_of_the_agent_is_not_kept(self) -> None:
        assert _contents(_render(turn(ASSISTANT, "answer", thinking="a chain of thought"))) == [("assistant", "answer")]


class TestToolCalls:
    def test_a_call_is_one_line_with_the_tool_and_what_it_was_asked(self) -> None:
        answer = turn(ASSISTANT, "ran it", calls=[call("Bash", {"command": "npm test"})])

        assert _contents(_render(answer)) == [("assistant", "ran it\n\n- `Bash`: `npm test`")]

    def test_a_turn_of_calls_only_is_a_message_of_lines(self) -> None:
        answer = turn(ASSISTANT, "", calls=[call("Read", {"file_path": "/work/a.py"}), call("Grep", {"pattern": "TODO"})])

        assert _contents(_render(answer)) == [("assistant", "- `Read`: `/work/a.py`\n- `Grep`: `TODO`")]

    @pytest.mark.parametrize(
        ("arguments", "shown"),
        [
            ({"command": "ls", "file_path": "/x"}, "ls"),
            ({"cmd": "make", "path": "/x"}, "make"),
            ({"file_path": "/x", "path": "/y"}, "/x"),
            ({"path": "/y", "pattern": "p"}, "/y"),
            ({"pattern": "p", "query": "q"}, "p"),
            ({"query": "q", "url": "u"}, "q"),
            ({"url": "https://example.com", "description": "d"}, "https://example.com"),
            ({"description": "d", "prompt": "p"}, "d"),
            ({"prompt": "ask"}, "ask"),
        ],
    )
    def test_the_argument_that_says_the_most_comes_first(self, arguments: dict[str, object], shown: str) -> None:
        line = _render(turn(ASSISTANT, "", calls=[call("Tool", arguments)]))[0].content

        assert line == f"- `Tool`: `{shown}`"

    def test_an_unknown_tool_shows_its_first_text_argument(self) -> None:
        line = _render(turn(ASSISTANT, "", calls=[call("Custom", {"count": 3, "label": "hello", "other": "later"})]))[0].content

        assert line == "- `Custom`: `hello`"

    def test_a_call_without_a_text_argument_is_just_the_tool(self) -> None:
        line = _render(turn(ASSISTANT, "", calls=[call("Ping", {"count": 3}), call("Idle")]))[0].content

        assert line == "- `Ping`\n- `Idle`"

    def test_a_blank_argument_is_skipped_for_the_next(self) -> None:
        line = _render(turn(ASSISTANT, "", calls=[call("Bash", {"command": "   ", "description": "list files"})]))[0].content

        assert line == "- `Bash`: `list files`"

    def test_a_call_that_failed_says_how(self) -> None:
        line = _render(turn(ASSISTANT, "", calls=[call("Bash", {"command": "false"}, exit_code=1)]))[0].content

        assert line == "- `Bash`: `false` (exit 1)"

    def test_a_long_argument_is_cut_and_stays_on_one_line(self) -> None:
        line = _render(turn(ASSISTANT, "", calls=[call("Bash", {"command": "echo " + "word\n  " * 100})]))[0].content

        shown = line.removeprefix("- `Bash`: `").removesuffix("`")
        assert len(shown) == 120
        assert shown.endswith("…")
        assert "\n" not in shown and "  " not in shown

    def test_an_argument_just_at_the_limit_is_not_cut(self) -> None:
        exact = "x" * 120

        assert _render(turn(ASSISTANT, "", calls=[call("Bash", {"command": exact})]))[0].content == f"- `Bash`: `{exact}`"

    def test_a_backtick_cannot_end_the_code_span(self) -> None:
        line = _render(turn(ASSISTANT, "", calls=[call("Bash", {"command": "echo `date`"})]))[0].content

        assert line == "- `Bash`: `echo 'date'`"

    def test_a_whole_file_handed_to_a_tool_costs_a_line(self) -> None:
        line = _render(turn(ASSISTANT, "", calls=[call("Write", {"content": "a" * 5_000_000})]))[0].content

        assert len(line) < 160


class TestCredentials:
    def test_a_key_in_a_prompt_an_answer_or_a_command_is_scrubbed(self) -> None:
        key = "sk-" + "a1" * 20
        messages = _render(
            turn(USER, f"use {key} for the call"),
            turn(ASSISTANT, f"I saw {key}", calls=[call("Bash", {"command": f"curl -H 'Authorization: Bearer {key}'"})]),
        )

        assert key not in "".join(message.content for message in messages)
        assert "[REDACTED_API_KEY]" in messages[0].content


class TestSendTimes:
    def test_a_message_keeps_the_time_of_its_turn(self) -> None:
        first, second = T0 + timedelta(minutes=1), T0 + timedelta(minutes=5)

        messages = _render(turn(USER, "a", at=first.timestamp()), turn(ASSISTANT, "b", at=second.timestamp()))

        assert [message.sent_at for message in messages] == [first, second]

    def test_the_first_message_is_sent_when_the_conversation_began_if_its_turn_has_no_time(self) -> None:
        messages = _render(turn(USER, "a"), turn(ASSISTANT, "b"), created_at=T0.timestamp())

        assert [message.sent_at for message in messages] == [T0, T0 + timedelta(milliseconds=1)]

    def test_a_message_without_a_time_is_sent_just_after_the_one_before(self) -> None:
        messages = _render(turn(USER, "a", at=T0.timestamp()), turn(ASSISTANT, "b"), turn(USER, "c"))

        assert [message.sent_at for message in messages] == [
            T0,
            T0 + timedelta(milliseconds=1),
            T0 + timedelta(milliseconds=2),
        ]

    def test_messages_before_the_first_time_the_agent_gave_are_placed_just_before_it(self) -> None:
        messages = _render(turn(USER, "a"), turn(ASSISTANT, "b"), turn(USER, "c", at=T0.timestamp()), turn(ASSISTANT, "d"))

        assert [message.sent_at for message in messages] == [
            T0 - timedelta(milliseconds=2),
            T0 - timedelta(milliseconds=1),
            T0,
            T0 + timedelta(milliseconds=1),
        ]

    def test_the_time_the_agent_gave_wins_over_when_the_conversation_began(self) -> None:
        stamped = T0 + timedelta(days=2)

        messages = _render(turn(USER, "a", at=stamped.timestamp()), created_at=T0.timestamp())

        assert messages[0].sent_at == stamped

    def test_without_any_time_the_conversation_ends_just_before_now(self) -> None:
        messages = _render(turn(USER, "a"), turn(ASSISTANT, "b"), turn(USER, "c"))

        assert [message.sent_at for message in messages] == [
            NOW - timedelta(milliseconds=3),
            NOW - timedelta(milliseconds=2),
            NOW - timedelta(milliseconds=1),
        ]

    def test_a_turn_not_after_the_one_before_is_sent_just_after_it(self) -> None:
        later, earlier = T0 + timedelta(hours=1), T0

        messages = _render(
            turn(USER, "a", at=later.timestamp()),
            turn(ASSISTANT, "b", at=earlier.timestamp()),
            turn(USER, "c", at=later.timestamp()),
        )

        assert [message.sent_at for message in messages] == [
            later,
            later + timedelta(milliseconds=1),
            later + timedelta(milliseconds=2),
        ]

    @pytest.mark.parametrize("stamp", [-5.0, 0.0, float("nan"), 4_102_444_801.0, 1.7e12])
    def test_a_time_that_cannot_be_one_counts_as_unknown(self, stamp: float) -> None:
        messages = _render(turn(USER, "a", at=T0.timestamp()), turn(ASSISTANT, "b", at=stamp))

        assert messages[1].sent_at == T0 + timedelta(milliseconds=1)

    def test_every_message_is_sent_strictly_after_the_one_before(self) -> None:
        messages = _render(*[turn(USER if i % 2 == 0 else ASSISTANT, f"m{i}", at=T0.timestamp()) for i in range(20)])

        sent = [message.sent_at for message in messages]
        assert sent == sorted(set(sent))
