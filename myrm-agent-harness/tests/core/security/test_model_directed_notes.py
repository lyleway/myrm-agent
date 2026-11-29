"""The part of a refusal result written for a person, cut from the notes that instruct the model."""

from __future__ import annotations

import pytest

from myrm_agent_harness.core.security.model_directed_notes import (
    DIAGNOSTIC_OPEN,
    ENGINE_LIMIT_OPEN,
    SELF_CORRECTION_OPEN,
    SYSTEM_NOTE_OPEN,
    user_facing_text,
)

_REASON = "Action rejected by user: use a dry run first"
# More than any input of the tests that do not exercise the bound.
_ROOM = 10_000
_OPENINGS = (SYSTEM_NOTE_OPEN, DIAGNOSTIC_OPEN, SELF_CORRECTION_OPEN, ENGINE_LIMIT_OPEN)


def test_text_without_a_note_is_unchanged() -> None:
    assert user_facing_text(_REASON, _ROOM) == _REASON
    assert user_facing_text("", _ROOM) == ""


@pytest.mark.parametrize(
    "tail",
    [
        f"\n\n{SYSTEM_NOTE_OPEN}Do not run it again.]",
        f"\n\n{DIAGNOSTIC_OPEN}\nDiagnostic ID: abc\nInstruction: choose a branch",
        f"\n\n{SYSTEM_NOTE_OPEN}Do not run it again.]\n\n{DIAGNOSTIC_OPEN}\nReason Code: x",
        f"\n\n{DIAGNOSTIC_OPEN}\nReason Code: x\n\n{SYSTEM_NOTE_OPEN}Stop.]",
        f"\n\n{SELF_CORRECTION_OPEN}\n**Diagnosed Cause**: x\n\nDiagnostic Hint: retry with a smaller input",
        f"\n\n{ENGINE_LIMIT_OPEN}max_replan_attempts exceeded (3). Stop trying to use this tool.",
    ],
)
def test_everything_from_the_first_note_on_is_cut(tail: str) -> None:
    assert user_facing_text(_REASON + tail, _ROOM) == _REASON


def test_a_marker_inside_a_sentence_is_not_a_note() -> None:
    text = (
        f"Tool said {SYSTEM_NOTE_OPEN}not a note] and {DIAGNOSTIC_OPEN} inline, "
        f"{SELF_CORRECTION_OPEN} and {ENGINE_LIMIT_OPEN}too"
    )
    assert user_facing_text(text, _ROOM) == text


def test_nothing_is_left_when_the_result_opens_with_a_note() -> None:
    assert user_facing_text(f"\n\n{SYSTEM_NOTE_OPEN}Stop.]", _ROOM) == ""


def test_no_more_than_max_chars_are_kept() -> None:
    assert user_facing_text("a" * 100, 10) == "a" * 10


def test_a_note_after_the_kept_part_does_not_shorten_it() -> None:
    assert user_facing_text("a" * 20 + f"\n\n{SYSTEM_NOTE_OPEN}Stop.]", 10) == "a" * 10


def test_a_note_inside_the_kept_part_cuts_it() -> None:
    assert user_facing_text("a" * 5 + f"\n\n{SYSTEM_NOTE_OPEN}Stop.]" + "a" * 100, 10) == "a" * 5


@pytest.mark.parametrize("opening", _OPENINGS)
def test_reading_only_the_head_gives_what_reading_everything_would(opening: str) -> None:
    """A note whose opening straddles the edge of what is read is still found, at every offset around it."""
    start = f"\n\n{opening}"
    max_chars = 50
    for before in range(max_chars - 3, max_chars + len(start) + 3):
        content = "x" * before + start + "tail" * 100
        whole = content[: content.find(start)]
        assert user_facing_text(content, max_chars) == whole[:max_chars], before
