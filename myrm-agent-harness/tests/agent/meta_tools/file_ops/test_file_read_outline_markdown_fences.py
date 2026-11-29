"""The Markdown outline follows CommonMark code fences.

A block ends only at a fence of the same character that is at least as long and has nothing after it, and a cut inside a
block still lists the headings after it. A view that starts below line 1 cannot see what is open above its first line,
so its scan starts at the cut. Reading every fence-looking line as a toggle turned the document inside out after a
traceback's ``~~~~^^^^`` line: headings vanished and code comments were listed. Frontmatter ends at its closing rule;
a first line of ``---`` without one is a thematic break, not YAML that runs to the end of the document. The heading
syntax and the indented-code rule follow CommonMark too: the documents at the end carry the lines its reference parser
reports.
"""

import pytest

from myrm_agent_harness.agent.meta_tools.file_ops.core.file_read.outline import (
    extract_file_outline,
    extract_truncated_outline,
)

_TICKS = "`" * 3


def _headings(*lines: str) -> list[str]:
    """What the outline of a whole Markdown document lists, without its header line."""
    return extract_file_outline("\n".join(lines), "doc.md").splitlines()[1:]


def _gutter_view(lines: list[str], first_line: int) -> str:
    """The lines a read shows from ``first_line`` on, each with the file's own line number in the gutter."""
    return "\n".join(f"{number:6}|{line}" for number, line in enumerate(lines, start=1) if number >= first_line)


def _remaining(*lines: str, next_offset: int) -> list[str]:
    """What the outline of a read cut before line ``next_offset`` lists, with its header line."""
    return extract_truncated_outline("\n".join(lines), "doc.md", next_offset=next_offset).splitlines()


def test_a_traceback_pointer_line_in_a_backtick_block_does_not_end_the_block() -> None:
    out = _headings(
        "# Title", "", f"{_TICKS}python", "Traceback (most recent call last):", "    ~~~~^^^^", _TICKS, "", "## After"
    )

    assert out == ["  - Line 1: # Title", "  - Line 8: ## After"]


def test_a_pointer_line_in_a_tilde_block_does_not_end_the_block() -> None:
    out = _headings("# Title", "", "~~~", "code", "~~~~^^^^", "~~~", "", "## After")

    assert out == ["  - Line 1: # Title", "  - Line 8: ## After"]


def test_a_shorter_fence_quoted_in_a_longer_one_stays_code() -> None:
    long_fence = "`" * 4

    out = _headings(
        "# Title",
        "",
        f"{long_fence}markdown",
        _TICKS,
        "# a heading in the quoted example",
        _TICKS,
        long_fence,
        "",
        "## After",
    )

    assert out == ["  - Line 1: # Title", "  - Line 9: ## After"]


def test_a_fence_of_the_other_character_does_not_end_a_block() -> None:
    out = _headings("# Title", "", f"{_TICKS}text", "~~~", "# inside", _TICKS, "", "## After")

    assert out == ["  - Line 1: # Title", "  - Line 8: ## After"]


def test_a_fence_line_with_text_after_it_does_not_end_a_block() -> None:
    out = _headings("# Title", "", f"{_TICKS}text", f"{_TICKS}python", "# inside", _TICKS, "", "## After")

    assert out == ["  - Line 1: # Title", "  - Line 8: ## After"]


def test_a_closing_fence_may_be_longer_than_the_opening_one() -> None:
    out = _headings("# Title", "", f"{_TICKS}text", "# inside", "`" * 5, "", "## After")

    assert out == ["  - Line 1: # Title", "  - Line 7: ## After"]


def test_three_backticks_around_a_word_on_one_line_are_inline_code_not_a_fence() -> None:
    out = _headings("# Title", "", f"{_TICKS}inline{_TICKS}", "", "## After")

    assert out == ["  - Line 1: # Title", "  - Line 5: ## After"]


def test_two_marker_characters_are_strikethrough_or_inline_code_not_a_fence() -> None:
    out = _headings("# Title", "", "~~struck~~ words", "``code`` words", "", "## After")

    assert out == ["  - Line 1: # Title", "  - Line 6: ## After"]


def test_a_fence_that_is_never_closed_runs_to_the_end_of_the_document() -> None:
    out = _headings("# Title", "", f"{_TICKS}text", "## inside, as far as the document says")

    assert out == ["  - Line 1: # Title"]


def test_a_read_cut_inside_a_block_lists_the_headings_after_it() -> None:
    out = _remaining(
        "# Title",
        "",
        "## Before",
        "",
        f"{_TICKS}python",
        "x = 1",
        "y = 2",
        "z = 3",
        _TICKS,
        "",
        "## After",
        "",
        "## Last",
        next_offset=8,
    )

    assert out == ["[OUTLINE OF REMAINING SYMBOLS (from line 8)]:", "  - Line 11: ## After", "  - Line 13: ## Last"]


def test_a_read_cut_inside_a_block_does_not_list_its_comments() -> None:
    out = _remaining("# Title", f"{_TICKS}python", "# comment one", "# comment two", _TICKS, "## After", next_offset=3)

    assert out == ["[OUTLINE OF REMAINING SYMBOLS (from line 3)]:", "  - Line 6: ## After"]


def test_a_read_cut_inside_the_frontmatter_does_not_list_its_comments() -> None:
    out = _remaining("---", "title: T", "# a yaml comment", "author: A", "---", "", "# Real", next_offset=3)

    assert out == ["[OUTLINE OF REMAINING SYMBOLS (from line 3)]:", "  - Line 7: # Real"]


def test_the_gutter_of_a_read_does_not_hide_a_fence() -> None:
    lines = ["# Title", "", f"{_TICKS}python", "    ~~~~^^^^", _TICKS, "", "## After"]
    view = _gutter_view(lines, first_line=1)

    assert extract_file_outline(view, "doc.md") == extract_file_outline("\n".join(lines), "doc.md")
    assert extract_file_outline(view, "doc.md").splitlines()[1:] == ["  - Line 1: # Title", "  - Line 7: ## After"]


_BLOCK_DOC = ["# Title", "", f"{_TICKS}python", "x = 1", "# comment", _TICKS, "", "## After", "", "## Last"]


def test_a_gutter_view_from_line_one_tracks_fences_from_the_top() -> None:
    out = extract_truncated_outline(_gutter_view(_BLOCK_DOC, first_line=1), "doc.md", next_offset=5).splitlines()

    assert out == ["[OUTLINE OF REMAINING SYMBOLS (from line 5)]:", "  - Line 8: ## After", "  - Line 10: ## Last"]


def test_a_view_that_starts_below_line_one_scans_from_the_cut() -> None:
    """The opening fence is above the view, so the closing fence on line 6 must not be taken for an opening one."""
    out = extract_truncated_outline(_gutter_view(_BLOCK_DOC, first_line=5), "doc.md", next_offset=7).splitlines()

    assert out == ["[OUTLINE OF REMAINING SYMBOLS (from line 7)]:", "  - Line 8: ## After", "  - Line 10: ## Last"]


_RULE_FIRST_DOC = ["---", "", "# Title", "", "## After"]


def test_a_first_line_rule_without_a_closing_rule_is_not_frontmatter() -> None:
    assert _headings(*_RULE_FIRST_DOC) == ["  - Line 3: # Title", "  - Line 5: ## After"]
    assert _remaining(*_RULE_FIRST_DOC, next_offset=3) == [
        "[OUTLINE OF REMAINING SYMBOLS (from line 3)]:",
        "  - Line 3: # Title",
        "  - Line 5: ## After",
    ]


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_frontmatter_with_a_closing_rule_is_skipped_whatever_the_line_ending(newline: str) -> None:
    doc = newline.join(["---", "title: T", "# a yaml comment", "---", "# Real", ""])

    assert extract_file_outline(doc, "doc.md").splitlines()[1:] == ["  - Line 5: # Real"]


def test_frontmatter_is_skipped_in_a_gutter_view_that_starts_at_line_one() -> None:
    lines = ["---", "title: T", "# a yaml comment", "---", "# Real"]

    out = extract_file_outline(_gutter_view(lines, first_line=1), "doc.md")

    assert out.splitlines()[1:] == ["  - Line 5: # Real"]


def test_a_view_that_starts_below_line_one_has_no_frontmatter() -> None:
    lines = ["# A", "text", "text", "text", "---", "# Real", "---", "## After"]

    out = extract_file_outline(_gutter_view(lines, first_line=5), "doc.md")

    assert out.splitlines()[1:] == ["  - Line 6: # Real", "  - Line 8: ## After"]


def test_empty_frontmatter_ends_at_the_next_rule() -> None:
    assert _headings("---", "---", "# Real", "---", "## After") == ["  - Line 3: # Real", "  - Line 5: ## After"]


def test_a_rule_may_have_trailing_blanks() -> None:
    assert _headings("--- ", "# a yaml comment", "---\t", "# Real") == ["  - Line 4: # Real"]


def test_an_indented_rule_is_not_a_frontmatter_rule() -> None:
    assert _headings("  ---", "# Title", "---", "## After") == ["  - Line 2: # Title", "  - Line 4: ## After"]
    assert _headings("---", "title: T", "  ---", "# in the yaml", "---", "# Real") == ["  - Line 6: # Real"]


def test_a_first_line_of_more_than_three_dashes_is_not_frontmatter() -> None:
    assert _headings("----", "# Title", "---", "## After") == ["  - Line 2: # Title", "  - Line 4: ## After"]


# Each document turns on one CommonMark rule. The expected lines are the headings the CommonMark reference parser
# (markdown-it-py) reports for the same text.
_COMMONMARK_DOCS = [
    pytest.param(["   # three", "", "    # four"], ["  - Line 1: # three"], id="indent_3_heading_4_code"),
    pytest.param(["####### seven", "###### six"], ["  - Line 2: ###### six"], id="atx_7_is_not_a_heading"),
    pytest.param(["#tag", "# real"], ["  - Line 2: # real"], id="hash_tag_is_not_a_heading"),
    pytest.param(
        [f"  {_TICKS}", "# hidden", f"  {_TICKS}", "# shown"],
        ["  - Line 4: # shown"],
        id="indented_fence_hides_heading",
    ),
    pytest.param(
        ["~~~~", "# hidden", "~~~", "# still hidden", "~~~~", "# shown"],
        ["  - Line 6: # shown"],
        id="tilde_fence_needs_equal_or_longer",
    ),
    pytest.param(
        [_TICKS, "# hidden", f"{_TICKS} text", "# still hidden", f"{_TICKS} `x`", "# also hidden", _TICKS, "# shown"],
        ["  - Line 8: # shown"],
        id="closing_line_with_text_does_not_close",
    ),
    pytest.param(
        [_TICKS, "# hidden", f"{_TICKS}   ", "# shown"], ["  - Line 4: # shown"], id="closing_line_with_spaces_closes"
    ),
    pytest.param(["``", "# heading", "``"], ["  - Line 2: # heading"], id="two_backticks_are_not_a_fence"),
    pytest.param(["# Title    ", "text"], ["  - Line 1: # Title"], id="trailing_blanks_do_not_make_code"),
]


@pytest.mark.parametrize(("lines", "expected"), _COMMONMARK_DOCS)
def test_the_outline_lists_the_headings_the_commonmark_reference_parser_lists(
    lines: list[str], expected: list[str]
) -> None:
    assert _headings(*lines) == expected
