"""Unit tests for line_remap — where the lines of one file content sit in another content."""

from __future__ import annotations

import itertools
import random

import pytest

from myrm_agent_harness.agent.meta_tools.file_ops.core.line_remap import (
    MATCH_LINE_LIMIT,
    LineRange,
    common_affixes,
    remap_line_ranges,
)


def _numbered(count: int) -> list[str]:
    return [f"line {n}" for n in range(1, count + 1)]


def _text(lines: list[str]) -> str:
    return "\n".join(lines)


def _remap_one(old: list[str], new: list[str], line_range: LineRange) -> LineRange | None:
    return remap_line_ranges(_text(old), _text(new), [line_range])[0]


class TestCommonAffixes:
    @pytest.mark.parametrize(
        ("old", "new", "expected"),
        [
            pytest.param("a b c d", "a X c d", (1, 2), id="one_line_changed"),
            pytest.param("a b", "a b c d", (2, 0), id="appended"),
            pytest.param("c d", "a b c d", (0, 2), id="prepended"),
            pytest.param("a b c", "a b c", (3, 0), id="identical_counts_each_line_once"),
            pytest.param("a a", "a a a", (2, 0), id="repeated_lines_are_not_counted_twice"),
            pytest.param("a b", "x y", (0, 0), id="nothing_in_common"),
            pytest.param("", "a", (0, 0), id="empty_old"),
        ],
    )
    def test_the_shared_leading_and_trailing_lines(self, old: str, new: str, expected: tuple[int, int]) -> None:
        assert common_affixes(old.split(" "), new.split(" ")) == expected


class TestRemapLineRanges:
    """A range follows its text: lines added or removed above move it, lines inside widen or narrow it."""

    def test_lines_added_above_move_a_range_down(self) -> None:
        old = _numbered(30)
        new = old[:2] + ["added"] * 10 + old[2:]

        assert _remap_one(old, new, (20, 22)) == (30, 32)

    def test_lines_removed_above_move_a_range_up(self) -> None:
        old = _numbered(30)

        assert _remap_one(old, old[:2] + old[7:], (20, 22)) == (15, 17)

    def test_lines_added_below_leave_a_range_where_it_is(self) -> None:
        old = _numbered(30)

        assert _remap_one(old, old + ["added"] * 5, (20, 22)) == (20, 22)

    def test_a_change_after_the_last_line_of_a_range_leaves_it_where_it_is(self) -> None:
        old = _numbered(30)
        new = old[:22] + ["added"] * 3 + old[22:]

        assert _remap_one(old, new, (20, 22)) == (20, 22)

    def test_lines_added_inside_a_range_widen_it(self) -> None:
        old = _numbered(30)
        new = old[:20] + ["added"] * 3 + old[20:]

        assert _remap_one(old, new, (19, 22)) == (19, 25)

    def test_lines_removed_inside_a_range_narrow_it(self) -> None:
        old = _numbered(30)

        assert _remap_one(old, old[:19] + old[21:], (19, 24)) == (19, 22)

    def test_lines_removed_at_the_start_of_a_range_leave_the_rest(self) -> None:
        old = _numbered(30)

        assert _remap_one(old, old[:17] + old[19:], (18, 24)) == (18, 22)

    def test_lines_removed_at_the_end_of_a_range_leave_the_rest(self) -> None:
        old = _numbered(30)

        assert _remap_one(old, old[:22] + old[24:], (18, 24)) == (18, 22)

    def test_a_range_whose_lines_were_all_removed_is_gone(self) -> None:
        old = _numbered(30)

        assert _remap_one(old, [*old[:19], *old[22:]], (20, 22)) is None

    def test_lines_replaced_inside_a_range_stand_for_the_lines_that_replaced_them(self) -> None:
        old = _numbered(30)
        new = [*old[:19], "new a", "new b", "new c", "new d", "new e", *old[22:]]

        assert _remap_one(old, new, (20, 22)) == (20, 24)

    def test_a_range_reaching_into_replaced_lines_covers_what_replaced_them(self) -> None:
        old = _numbered(30)
        new = [*old[:19], "new a", "new b", *old[22:]]

        assert _remap_one(old, new, (15, 20)) == (15, 21)
        assert _remap_one(old, new, (22, 26)) == (20, 25)

    def test_each_range_moves_on_its_own(self) -> None:
        old = _numbered(30)
        new = old[:10] + ["added"] * 4 + old[10:]

        moved = remap_line_ranges(_text(old), _text(new), [(5, 5), (15, 16), (25, 30)])

        assert moved == [(5, 5), (19, 20), (29, 34)]

    def test_two_distant_changes_move_the_ranges_between_and_beyond_them_by_what_each_added(self) -> None:
        # What a formatter does: wraps a line near the top and drops a blank line near the bottom.
        old = _numbered(60)
        old[49] = ""
        new = list(old)
        new[2:3] = ["line 3 (", "wrapped", ")"]
        del new[51]

        moved = remap_line_ranges(_text(old), _text(new), [(1, 2), (20, 21), (51, 52), (58, 60)])

        assert moved == [(1, 2), (22, 23), (52, 53), (59, 61)]

    def test_identical_contents_move_nothing(self) -> None:
        old = _numbered(10)

        assert remap_line_ranges(_text(old), _text(old), [(1, 1), (4, 9)]) == [(1, 1), (4, 9)]

    def test_a_range_that_starts_after_the_last_line_is_gone(self) -> None:
        old = _numbered(10)

        assert _remap_one(old, [*old, "more"], (11, 12)) is None
        assert _remap_one(old, [*old, "more"], (0, 3)) is None

    def test_a_range_that_ends_after_the_last_line_is_cut_at_it(self) -> None:
        old = _numbered(10)

        assert _remap_one(old, ["added", *old], (8, 40)) == (9, 11)

    def test_a_block_of_changed_lines_too_large_to_match_gives_up_the_ranges_inside_it(self) -> None:
        old = _numbered(1500)
        new = [*old[:100], *(f"rewritten {n}" for n in range(MATCH_LINE_LIMIT + 100)), *old[1300:]]

        moved = remap_line_ranges(_text(old), _text(new), [(50, 51), (700, 701), (1400, 1401)])

        # The ranges outside the rewritten block still move with the file: 1100 lines replaced 1200.
        assert moved == [(50, 51), None, (1400 - 1200 + 1100, 1401 - 1200 + 1100)]


def _random_edit(rng: random.Random, lines: list[str], fresh: itertools.count[int]) -> tuple[list[str], int, int]:
    """Insert, remove or replace a few lines at random; also the 0-indexed half-open span of ``lines`` it removed."""
    first = rng.randrange(len(lines) + 1)
    kind = rng.choice(["insert", "delete", "replace"])
    removed = 0 if kind == "insert" or first == len(lines) else rng.randint(1, min(5, len(lines) - first))
    added = [f"fresh {next(fresh)}" for _ in range(0 if kind == "delete" else rng.randint(1, 5))]
    return lines[:first] + added + lines[first + removed :], first, first + removed


def _touches(span_start: int, span_end: int, line_range: LineRange) -> bool:
    """Whether an edit that removed ``lines[span_start:span_end]`` (or inserted before ``span_start`` when the span is
    empty) reached into the 1-indexed, inclusive ``line_range``."""
    first, end = line_range[0] - 1, line_range[1]
    if span_start == span_end:
        return first < span_start < end
    return span_start < end and span_end > first


class TestRemapKeepsTheTextOfARange:
    """Against an oracle: every line is unique text, so where a line went is known."""

    @pytest.mark.parametrize("seed", range(60))
    def test_a_range_follows_its_text_through_random_edits(self, seed: int) -> None:
        rng = random.Random(seed)
        fresh = itertools.count()
        lines = [f"marker {n}" for n in range(40)]
        start = rng.randrange(30)
        tracked: LineRange | None = (start + 1, start + 1 + rng.randint(0, 5))
        owned = lines[tracked[0] - 1 : tracked[1]]

        for _ in range(8):
            if tracked is None or len(lines) < 8:
                break
            first_text, last_text = lines[tracked[0] - 1], lines[tracked[1] - 1]
            new_lines, span_start, span_end = _random_edit(rng, lines, fresh)

            moved = remap_line_ranges(_text(lines), _text(new_lines), [tracked])[0]

            survivors = [new_lines.index(line) + 1 for line in owned if line in new_lines]
            if survivors:
                # Whatever the edit did, the range still covers every line of the text it named that is left.
                assert moved is not None
                assert moved[0] <= min(survivors)
                assert moved[1] >= max(survivors)
            if not _touches(span_start, span_end, tracked):
                # An edit that did not reach the range only moves it, line for line.
                assert moved == (new_lines.index(first_text) + 1, new_lines.index(last_text) + 1)
            lines, tracked = new_lines, moved
            owned = [line for line in owned if line in lines]
