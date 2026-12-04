"""The words that ask a live model for every listed call in one response."""

from __future__ import annotations

import pytest

from tests.support.one_response_prompt import one_response_request, one_response_rules


def test_the_request_asks_for_all_calls_in_one_response_and_numbers_each_call_after_it() -> None:
    lines = one_response_request(["a: 1", "b: 2", "c: 3"]).splitlines()

    assert lines[1:] == ["1. a: 1", "2. b: 2", "3. c: 3"]
    assert lines[0] == (
        "Make these three calls in your next response, all three in that one response; you get all three results together afterwards. "
        "None of the calls needs the result of another:"
    )


@pytest.mark.parametrize(("count", "word"), [(3, "three"), (4, "four"), (8, "eight"), (12, "twelve")])
def test_the_count_is_written_out_for_every_list_length_the_tests_send(count: int, word: str) -> None:
    first_line = one_response_request(["call"] * count).splitlines()[0]

    assert first_line.startswith(f"Make these {word} calls in your next response, all {word} in that one response;")


def test_a_list_length_without_a_word_is_refused_instead_of_asked_for_vaguely() -> None:
    with pytest.raises(KeyError):
        one_response_request(["call"] * 5)


def test_a_note_sits_between_the_ask_and_the_sentence_that_the_calls_are_independent() -> None:
    first_line = one_response_request(["a", "b", "c"], note="The first one only waits.").splitlines()[0]

    assert "results together afterwards. The first one only waits. None of the calls needs the result of another:" in first_line


def test_the_rules_say_every_result_comes_back_together_and_the_whole_list_belongs_in_the_next_response() -> None:
    rules = one_response_rules(
        "You hand chores to workers.", how_they_run="The manager runs the calls side by side", noun="chores"
    )

    assert rules == (
        "You hand chores to workers. The manager runs the calls side by side, and you get every result together afterwards. "
        "A user who lists several chores wants every one of them in your very next response, before any result exists: "
        "you never need one result before you make the next call. Never combine chores into one call."
    )
