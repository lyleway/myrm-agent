"""The lexical reading and the fold of a deep path (PTC repair roadmap G2).

A fold keeps what a verdict can depend on (the head down to the deepest forbidden zone, every protected name where it
stands, the tail) and drops the rest for a placeholder. Its invariant is that no verdict changes: the oracle below
answers from the full path with no depth limit, and the fold must give the same answer, with no miss and no extra refusal.
"""

from __future__ import annotations

import random
from pathlib import Path

import pytest

from myrm_agent_harness.agent.security.path_floor.fold import (
    HEAD_FLOOR,
    MAX_LEADING_PARENTS,
    TAIL_SEGMENTS,
    count_segments,
    fold_head,
    fold_path,
    lexical_reading,
    needs_fold,
)
from myrm_agent_harness.agent.security.path_floor.literals import PROTECTED_LITERAL_SEGMENTS
from myrm_agent_harness.agent.security.path_security import (
    EXECUTABLE_GIT_METADATA_PATTERNS,
    MAX_PATH_LENGTH,
    MAX_PATH_SEGMENTS,
    PROTECTED_INSTRUCTION_PATTERNS,
)
from myrm_agent_harness.agent.security.types import PathPolicy
from myrm_agent_harness.core.security.path.pattern import first_matching_pattern

_PROTECTED_PATTERNS = (*PROTECTED_INSTRUCTION_PATTERNS, *EXECUTABLE_GIT_METADATA_PATTERNS)


def _segments(path: str) -> list[str]:
    return [segment for segment in path.split("/") if segment]


class TestCountSegments:
    @pytest.mark.parametrize(
        ("path", "count"),
        [("", 0), ("/", 0), ("//", 0), ("/a", 1), ("/a/b", 2), ("a/b/", 2), ("/" * 5000, 0), ("x" * 9000, 1)],
    )
    def test_segments_are_counted_without_the_leading_and_trailing_separators(self, path: str, count: int) -> None:
        assert count_segments(path) == count


class TestLexicalReading:
    @pytest.mark.parametrize(
        ("spelled", "reading"),
        [
            ("a/b", "a/b"),
            ("a/../b", "b"),
            ("a\\..\\b", "b"),
            ("/a/./b//c", "/a/b/c"),
            ("/" + ".\\" * 1000 + "etc/passwd", "/etc/passwd"),
            ("/../../etc", "/etc"),
            ("a/../../b", "../b"),
        ],
    )
    def test_every_separator_and_dot_is_read(self, spelled: str, reading: str) -> None:
        assert lexical_reading(spelled) == reading

    def test_leading_parents_of_a_relative_reading_are_clamped(self) -> None:
        assert lexical_reading("../" * 100 + "x") == "/".join([".."] * MAX_LEADING_PARENTS + ["x"])
        assert lexical_reading("../" * 100) == "/".join([".."] * MAX_LEADING_PARENTS)
        assert lexical_reading("../" * MAX_LEADING_PARENTS + "x") == "/".join([".."] * MAX_LEADING_PARENTS + ["x"])

    def test_a_name_that_only_starts_with_two_dots_is_no_parent(self) -> None:
        assert lexical_reading("..hidden/" * 3 + "x") == "..hidden/" * 3 + "x"


class TestFoldHead:
    def test_the_head_is_at_least_the_floor_whatever_the_zones_are(self) -> None:
        assert fold_head(PathPolicy(forbidden_paths=frozenset())) == HEAD_FLOOR
        assert fold_head(PathPolicy(forbidden_paths=frozenset({"/etc"}))) == HEAD_FLOOR

    def test_the_head_reaches_as_deep_as_the_deepest_zone(self) -> None:
        zone = "/" + "/".join(f"z{i}" for i in range(31))
        assert fold_head(PathPolicy(forbidden_paths=frozenset({"/etc", zone}))) == 31

    def test_a_zone_is_as_deep_as_the_directory_it_resolves_to(self, tmp_path: Path) -> None:
        deep = tmp_path.resolve().joinpath(*(f"d{i}" for i in range(30)))
        deep.mkdir(parents=True)
        link = tmp_path / "zone_link"
        link.symlink_to(deep)
        assert count_segments(str(link)) < 30 < count_segments(str(deep))
        assert fold_head(PathPolicy(forbidden_paths=frozenset({str(link)}))) == count_segments(str(deep))

    def test_the_default_zones_fit_inside_the_floor(self) -> None:
        assert fold_head(PathPolicy()) == HEAD_FLOOR


class TestNeedsFold:
    def test_a_path_is_folded_past_the_text_or_the_segment_limit(self) -> None:
        assert not needs_fold("/" + "/".join(["a"] * MAX_PATH_SEGMENTS))
        assert needs_fold("/" + "/".join(["a"] * (MAX_PATH_SEGMENTS + 1)))
        assert not needs_fold("/" + "a" * (MAX_PATH_LENGTH - 1))
        assert needs_fold("/" + "a" * MAX_PATH_LENGTH)


class TestFoldPath:
    def test_a_path_within_the_head_and_the_tail_is_kept_whole(self) -> None:
        path = "/" + "/".join(f"s{i}" for i in range(HEAD_FLOOR + TAIL_SEGMENTS))
        assert fold_path(path, HEAD_FLOOR) == path

    def test_a_kept_whole_path_past_the_segment_limit_has_no_fold(self) -> None:
        path = "/" + "/".join(f"s{i}" for i in range(MAX_PATH_SEGMENTS + 1))
        assert fold_path(path, MAX_PATH_SEGMENTS) is None

    def test_the_middle_is_one_placeholder_between_the_head_and_the_tail(self) -> None:
        names = [f"s{i}" for i in range(500)]
        folded = fold_path("/" + "/".join(names), HEAD_FLOOR)
        assert folded == "/" + "/".join([*names[:HEAD_FLOOR], "_", *names[-TAIL_SEGMENTS:]])

    def test_a_relative_path_folds_the_same_way(self) -> None:
        names = [f"s{i}" for i in range(500)]
        folded = fold_path("/".join(names), HEAD_FLOOR)
        assert folded == "/".join([*names[:HEAD_FLOOR], "_", *names[-TAIL_SEGMENTS:]])

    def test_a_protected_name_stays_where_it_stands_with_a_placeholder_on_each_side(self) -> None:
        names = [f"s{i}" for i in range(300)]
        names[100] = "AGENTS.md"
        folded = fold_path("/" + "/".join(names), HEAD_FLOOR)
        assert folded == "/" + "/".join([*names[:HEAD_FLOOR], "_", "AGENTS.md", "_", *names[-TAIL_SEGMENTS:]])

    def test_a_protected_name_next_to_the_head_or_the_tail_needs_no_placeholder_there(self) -> None:
        names = [f"s{i}" for i in range(300)]
        names[HEAD_FLOOR] = ".git"
        names[-TAIL_SEGMENTS - 1] = "hooks"
        folded = fold_path("/" + "/".join(names), HEAD_FLOOR)
        assert folded == "/" + "/".join([*names[: HEAD_FLOOR + 1], "_", "hooks", *names[-TAIL_SEGMENTS:]])

    def test_a_name_matches_whole_and_in_any_case(self) -> None:
        names = [f"s{i}" for i in range(300)]
        names[100], names[200] = "agents.MD", "AGENTS.md.bak"
        folded = fold_path("/" + "/".join(names), HEAD_FLOOR)
        assert folded is not None
        assert "agents.MD" in folded and "AGENTS.md.bak" not in folded

    def test_a_fold_that_would_name_more_than_the_limit_is_refused(self) -> None:
        names = [f"s{i}" for i in range(500)]
        assert (
            fold_path("/" + "/".join(names), MAX_PATH_SEGMENTS - TAIL_SEGMENTS) is None
        )  # head + tail + a placeholder
        crowded = [".git"] * 200
        assert fold_path("/" + "/".join(crowded), HEAD_FLOOR) is None  # every kept name is a segment of its own

    @pytest.mark.parametrize("path", ["", "/", "//", "/" * 5000, "a", "/a/b"])
    def test_degenerate_paths_are_returned_as_they_are(self, path: str) -> None:
        assert fold_path(path, HEAD_FLOOR) == path


def _oracle(path: str, zones: list[list[str]]) -> tuple[bool, bool]:
    """Whether the full path lies in a zone and whether it is a protected file, answered with no depth limit."""
    parts = _segments(path)
    in_zone = any(parts[: len(zone)] == zone for zone in zones)
    return in_zone, first_matching_pattern(path, _PROTECTED_PATTERNS) is not None


class TestFoldKeepsEveryVerdict:
    """A fold of a random deep path answers the oracle's question the way the full path does: no miss, no extra refusal."""

    def test_random_paths_keep_their_verdicts(self) -> None:
        rng = random.Random(20261130)
        names = list(PROTECTED_LITERAL_SEGMENTS)
        folded_count = 0
        for _ in range(600):
            zone_depth = rng.randint(2, 40)
            zone = [f"z{rng.randint(0, 3)}_{i}" for i in range(zone_depth)]
            zones = [zone, [f"y{i}" for i in range(rng.randint(2, 40))]]
            inside = rng.random() < 0.5
            head = zone if inside else [f"q{i}" for i in range(zone_depth)]
            body = [rng.choice("abc") * rng.randint(1, 3) for _ in range(rng.randint(40, 240))]
            for _ in range(rng.randint(0, 3)):
                body.insert(rng.randint(0, len(body)), rng.choice(names))
            parts = [*head, *body]
            path = "/" + "/".join(parts)
            if len(path) > 4000:
                continue
            fold_head_size = max(HEAD_FLOOR, *(len(z) for z in zones))
            folded = fold_path(path, fold_head_size)
            assert folded is not None, (fold_head_size, path[:80])
            folded_count += folded != path
            assert _oracle(folded, zones) == _oracle(path, zones), path[:120]
        assert folded_count > 150

    @pytest.mark.parametrize("zone_depth", [1, 5, 24, 25, 40, 46])
    def test_a_path_in_a_zone_of_any_depth_keeps_its_prefix(self, zone_depth: int) -> None:
        zone = [f"z{i}" for i in range(zone_depth)]
        path = "/" + "/".join([*zone, *["a"] * 300, "f.txt"])
        folded = fold_path(path, max(HEAD_FLOOR, zone_depth))
        assert folded is not None
        assert _oracle(folded, [zone])[0]
