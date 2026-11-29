"""What every source of saved sessions shares: how a conversation is titled."""

from __future__ import annotations

import pytest

from myrm_agent_harness.runtime.context.transcripts.sessions import title_of


@pytest.mark.parametrize(
    ("prompt", "title"),
    [
        ("fix the build", "fix the build"),
        ("\n\n  fix   the\tbuild \nand then the tests", "fix the build"),
        ("   \n \t \n", ""),
        ("", ""),
        ("x" * 100, "x" * 80),
    ],
)
def test_a_title_is_the_first_line_with_words_in_it_on_one_line_and_cut_to_the_length_of_a_title(
    prompt: str, title: str
) -> None:
    assert title_of(prompt) == title
