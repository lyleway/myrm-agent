"""Bounded replace: a long text is cut into overlapping chunks, each matched in a window that ends at a clean cut."""

from __future__ import annotations

import re

import pytest

from myrm_agent_harness.core.security.redact.bounded_replace import (
    _CHUNK_OVERLAP,
    _CUT_REACH,
    _REDACT_REGEX_CHUNK_SIZE,
    _clean_cut,
    _replace_pattern_bounded,
)

_CHUNK_END = _REDACT_REGEX_CHUNK_SIZE + _CHUNK_OVERLAP
_SECRET = "SECRETabcdefghijklmnop"
_TEXT_LENGTH = 40_000


class TestAMatchAtTheEndOfAChunk:
    """The first chunk ends inside the overlap, so it sees a match there cut short; the next chunk sees it whole."""

    @pytest.mark.parametrize("boundary", [_CHUNK_END, _CHUNK_END + _REDACT_REGEX_CHUNK_SIZE])
    def test_the_whole_match_is_replaced(self, boundary: int) -> None:
        pattern = re.compile(r"SECRET[a-z]+")
        for offset in range(boundary - len(_SECRET) - 2, boundary + 2):
            text = "." * offset + _SECRET + "." * (_TEXT_LENGTH - offset - len(_SECRET))
            assert _replace_pattern_bounded(text, pattern, "X") == "." * offset + "X" + "." * (
                _TEXT_LENGTH - offset - len(_SECRET)
            ), offset

    def test_a_match_inside_the_overlap_is_replaced_once(self) -> None:
        pattern = re.compile(r"SECRET[a-z]+")
        offset = _REDACT_REGEX_CHUNK_SIZE + 100
        text = "." * offset + _SECRET + "." * (_TEXT_LENGTH - offset - len(_SECRET))
        assert _replace_pattern_bounded(text, pattern, "X").count("X") == 1


class TestAMatchAsLongAsTheOverlap:
    """A window holds `_CHUNK_OVERLAP` characters past its chunk, so a match that long lies whole wherever it starts."""

    @pytest.mark.parametrize(
        "offset",
        [0, 8_191, _REDACT_REGEX_CHUNK_SIZE - 1, _REDACT_REGEX_CHUNK_SIZE, 2 * _REDACT_REGEX_CHUNK_SIZE - 1],
    )
    def test_the_whole_match_is_replaced(self, offset: int) -> None:
        matched = "<" + "a" * (_CHUNK_OVERLAP - 2) + ">"
        rest = _TEXT_LENGTH - offset - len(matched)
        text = "." * offset + matched + "." * rest

        assert _replace_pattern_bounded(text, re.compile(r"<a+>"), "X") == "." * offset + "X" + "." * rest


_LONG_VALUE = "a" * (_CHUNK_OVERLAP + 2_000)
_PATTERN = re.compile(r"KEY=[a-z]+")
_FILLER_LINE = "." * 79 + "\n"


def _lines(count: int) -> str:
    return _FILLER_LINE * count


class TestAValueLongerThanTheOverlapOnOneLine:
    """A chunk and its window end at a line end, so the whole line is in one window."""

    @pytest.mark.parametrize("start_line", [185, 200, 203, 204, 205, 390, 408])
    def test_a_value_that_crosses_the_end_of_its_window_is_replaced_whole(self, start_line: int) -> None:
        # Lines start at multiples of 80: these start lines put the value across the first or the second chunk end.
        text = _lines(start_line) + f"KEY={_LONG_VALUE}\n" + _lines(150)
        assert len(text) > 2 * _REDACT_REGEX_CHUNK_SIZE

        assert _replace_pattern_bounded(text, _PATTERN, "X") == _lines(start_line) + "X\n" + _lines(150)

    def test_a_quoted_value_with_spaces_is_replaced_whole(self) -> None:
        """The cut falls at the line end, not at a space inside the value, where the closing quote is out of reach."""
        value = "word " * 1_200  # 6,000 characters on the line that holds the end of the first chunk
        text = _lines(200) + f'KEY="{value}"\n' + _lines(150)

        assert _replace_pattern_bounded(text, re.compile(r'KEY="[^"]*"'), "X") == _lines(200) + "X\n" + _lines(150)

    def test_a_value_between_two_spaces_on_a_line_without_a_line_end_is_replaced_whole(self) -> None:
        before = "word " * 3_200  # one line of 16,000 characters
        text = before + f"KEY={_LONG_VALUE} " + "word " * 3_000

        assert _replace_pattern_bounded(text, _PATTERN, "X") == before + "X " + "word " * 3_000

    def test_a_value_between_two_commas_in_minified_json_is_replaced_whole(self) -> None:
        before = ",".join(f'"k{i}":"v{i}"' for i in range(1_100))  # 15,379 characters: the value ends past 20,480
        after = ",".join(f'"k{i}":"v{i}"' for i in range(1_100, 2_000))
        text = before + f',"KEY={_LONG_VALUE}",' + after
        assert not re.search(r"\s", text)

        assert _replace_pattern_bounded(text, _PATTERN, "X") == before + ',"X",' + after

    def test_a_text_with_no_separator_in_reach_is_cut_at_the_size_of_the_chunk(self) -> None:
        matched = "<" + "a" * (_CHUNK_OVERLAP + 500) + ">"
        offset = _REDACT_REGEX_CHUNK_SIZE - 10
        text = "." * offset + matched + "." * (_TEXT_LENGTH - offset - len(matched))

        assert _replace_pattern_bounded(text, re.compile(r"<a+>"), "X") == text


class TestAValueThatStartsBeforeTheEndOfAChunk:
    """The window reaches on to a clean cut as well, so a match that starts in the chunk ends in the window."""

    @pytest.mark.parametrize("key_offset", [-2, -1, 0, 1, 2])
    def test_a_value_after_a_key_that_the_end_of_the_chunk_cuts_is_replaced_whole(self, key_offset: int) -> None:
        # The chunk ends at the space after `KEY:`, 4,096 characters before the window ends inside the value.
        offset = _REDACT_REGEX_CHUNK_SIZE + key_offset
        text = "." * offset + f"KEY: {_LONG_VALUE} " + "." * 20_000

        assert _replace_pattern_bounded(text, re.compile(r"KEY: [a-z]+"), "X") == "." * offset + "X " + "." * 20_000


class TestAChunkStartsOnALineStart:
    def test_a_line_anchor_does_not_match_inside_a_line(self) -> None:
        """A chunk ends at a line end, so the next one starts on a line start and `^` finds no line in the middle of one."""
        text = "." * _REDACT_REGEX_CHUNK_SIZE + "KEY=abc\n" + _lines(300)
        assert len(text) > 2 * _REDACT_REGEX_CHUNK_SIZE

        assert _replace_pattern_bounded(text, re.compile(r"^KEY=[a-z]+", re.MULTILINE), "X") == text

    @pytest.mark.parametrize("offset", range(_REDACT_REGEX_CHUNK_SIZE - 12, _REDACT_REGEX_CHUNK_SIZE + 12))
    def test_a_short_match_near_the_chunk_end_is_replaced_once(self, offset: int) -> None:
        text = "." * offset + "KEY=abc\n" + _lines(300)
        expected = _PATTERN.sub("X", text)

        assert expected.count("X") == 1
        assert _replace_pattern_bounded(text, _PATTERN, "X") == expected


class TestACleanCut:
    def test_a_cut_reaches_the_end_of_the_line_that_holds_the_character_before_it(self) -> None:
        text = "." * 20 + "\n" + "." * 50

        assert _clean_cut(text, 10) == 21

    def test_a_cut_right_after_a_line_end_stays(self) -> None:
        text = "." * 9 + "\n" + "." * 50

        assert _clean_cut(text, 10) == 10

    def test_a_cut_with_no_line_end_in_reach_falls_before_the_next_separator(self) -> None:
        text = "." * 20 + " ." + "." * 50

        assert _clean_cut(text, 10) == 20

    @pytest.mark.parametrize("separator", [",", ";", "\t", " "])
    def test_every_separator_ends_a_cut(self, separator: str) -> None:
        assert _clean_cut("." * 12 + separator + "." * 50, 10) == 12

    def test_a_line_end_beyond_the_reach_is_not_used(self) -> None:
        text = "." * (10 + _CUT_REACH) + "\n" + "." * 50

        assert _clean_cut(text, 10) == 10

    def test_a_cut_with_nothing_in_reach_stays_at_its_nominal_end(self) -> None:
        assert _clean_cut("." * 100_000, 10) == 10

    def test_a_nominal_end_past_the_text_is_the_end_of_the_text(self) -> None:
        assert _clean_cut("." * 15, 20) == 15
