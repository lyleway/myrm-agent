"""What one call may spend, and the deep zones a fold must still reach (PTC repair roadmap G1, G2, G12).

Resolving a path costs time in proportion to its segments, so the floor charges every reading ``READING_COST`` plus the
segments it resolves to against ``CALL_BUDGET``. The checks assert counts and verdicts, never milliseconds.
"""

from __future__ import annotations

import random
import sys
from pathlib import Path

import pytest

from myrm_agent_harness.agent.security.path_floor import CALL_BUDGET, READING_COST, floor
from myrm_agent_harness.agent.security.path_floor.candidates import MAX_LEAVES, MCP_EXTRA_PATH_KEYS
from myrm_agent_harness.agent.security.path_floor.fold import HEAD_FLOOR, TAIL_SEGMENTS, count_segments
from myrm_agent_harness.agent.security.types import PathPolicy
from myrm_agent_harness.core.security.path import MAX_PATH_SEGMENTS
from myrm_agent_harness.core.security.tool_registry.file_args import FILE_ARG_KEYS
from tests.agent.security.path_floor.conftest import World
from tests.support.floor_hits import floor_hit_count

_TOO_LARGE = "Path policy violation: the paths in this call are too large to check"
_HUMAN_ONLY = (
    "Path policy violation: protected instruction files and git hook or config files can only be changed by the user, "
    "not from a script"
)

POSIX_ONLY = pytest.mark.skipif(sys.platform == "win32", reason="deep real directory chains are POSIX paths here")


def _deep_dir(world: World, depth: int) -> Path:
    """A real chain of *depth* one-letter directories: short names keep it inside ``PATH_MAX`` (1,024 on macOS)."""
    leaf = world.workspace.joinpath(*["d"] * depth)
    leaf.mkdir(parents=True)
    return leaf


@POSIX_ONLY
class TestBudget:
    @pytest.mark.parametrize("depth", [50, 390])
    def test_a_call_resolving_many_deep_paths_is_cut_off_at_the_segments_it_may_spend(
        self, world: World, depth: int
    ) -> None:
        """Each text spells two segments and resolves to ``depth`` more: the budget allows ``CALL_BUDGET // cost`` of them."""
        (world.workspace / "s").symlink_to(_deep_dir(world, depth))
        cost = READING_COST + count_segments(str((world.workspace / "s" / "x0").resolve()))
        passes = CALL_BUDGET // cost
        assert 0 < passes < 40
        texts = [f"s/x{index}" for index in range(passes + 5)]

        kind = "budget_exhausted"
        before = floor_hit_count(kind)
        assert world.refusal({"paths": texts[:passes]}) is None
        assert floor_hit_count(kind) == before
        assert world.refusal({"paths": texts[: passes + 1]}) == _TOO_LARGE
        assert floor_hit_count(kind) == before + 1

    def test_short_ids_cost_nothing_and_ask_the_path_policy_nothing(
        self, world: World, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        calls: list[str] = []
        monkeypatch.setattr(floor, "check_path_policy", lambda raw, *_args, **_kw: calls.append(raw))
        assert world.refusal({"ids": [f"id{index}" for index in range(1000)]}) is None
        assert calls == []

    def test_each_distinct_text_is_charged_once(self, world: World) -> None:
        many = [f"docs/file{index}.txt" for index in range(CALL_BUDGET)]
        assert world.refusal({"paths": many}) == _TOO_LARGE
        assert world.refusal({"paths": ["docs/same.txt"] * 5000}) is None

    def test_a_call_past_the_leaf_limit_is_refused_and_counted(self, world: World) -> None:
        before = floor_hit_count("budget_exhausted")
        assert world.refusal({"junk": ["x"] * (MAX_LEAVES + 1)}) == _TOO_LARGE
        assert floor_hit_count("budget_exhausted") == before + 1


class TestEveryKeyEveryPayload:
    """No path key lets a payload through that a plain call would not: the floor reads the shared keys and the MCP extras."""

    @pytest.mark.parametrize("key", [*FILE_ARG_KEYS, *MCP_EXTRA_PATH_KEYS])
    @pytest.mark.parametrize("payload", ["~/.ssh/id_rsa", "/etc/passwd", "AGENTS.md", ".git/hooks/pre-commit"])
    def test_a_forbidden_or_protected_payload_is_refused_under_every_key(
        self, world: World, key: str, payload: str
    ) -> None:
        assert world.refusal({key: payload}) is not None

    @pytest.mark.parametrize("key", [*FILE_ARG_KEYS, *MCP_EXTRA_PATH_KEYS])
    def test_a_benign_payload_passes_under_every_key(self, world: World, key: str) -> None:
        assert world.refusal({key: "reports/q1.csv"}) is None
        assert world.refusal({key: "/tmp/data.csv"}) is None

    def test_a_dotenv_file_is_an_ask_the_floor_lets_through(self, world: World) -> None:
        """Sensitive files other than protected instructions are asked about by the engine, never refused by the floor."""
        assert world.keyed("/outside/.env") is None


@POSIX_ONLY
class TestDeepZones:
    """E15: a zone deeper than the fold's head floor must still be reached; the head is as deep as the deepest zone."""

    @staticmethod
    def _zone(depth: int) -> list[str]:
        return [f"zd{index}" for index in range(depth)]

    def _policy(self, depth: int) -> PathPolicy:
        return PathPolicy(forbidden_paths=frozenset({"/" + "/".join(self._zone(depth))}), access_roots=())

    @pytest.mark.parametrize("depth", [2, 5, 24, 25, 30, 40, 46, 47, 48, 60])
    def test_a_path_inside_a_zone_of_any_depth_is_refused_and_a_path_beside_it_passes_where_it_can(
        self, world: World, depth: int
    ) -> None:
        policy = self._policy(depth)
        inside = "/" + "/".join([*self._zone(depth), *["a"] * 200, "f.txt"])
        beside = "/" + "/".join([*self._zone(depth - 1), "sibling", *["a"] * 200, "f.txt"])
        assert world.refusal({"path": inside}, policy) is not None, depth
        verdict = world.refusal({"path": beside}, policy)
        if depth <= 47:
            assert verdict is None, depth
        else:
            assert verdict == _TOO_LARGE, (
                "a zone deeper than the fold can keep fails closed for any path that needs a fold"
            )

    @pytest.mark.parametrize("depth", [46, 47])
    def test_the_deepest_head_with_one_protected_name_is_the_edge_of_what_a_fold_can_hold(
        self, world: World, depth: int
    ) -> None:
        """At 46 and 47 the head, the tail and a kept name no longer fit in 64 segments, so the call fails closed."""
        policy = self._policy(depth)
        body = ["a"] * 100
        body[50] = "AGENTS.md"
        path = "/" + "/".join(["q"] * depth + body + ["f.txt"])
        assert depth > HEAD_FLOOR and depth + TAIL_SEGMENTS + 3 > MAX_PATH_SEGMENTS
        assert world.refusal({"path": path}, policy) is not None

    def test_a_zone_that_is_itself_a_link_to_a_deep_chain_is_as_deep_as_the_chain(self, world: World) -> None:
        chain = world.root.joinpath(*(f"k{index}" for index in range(37)))
        chain.mkdir(parents=True)
        link = world.root / "zone_link"
        link.symlink_to(chain)
        assert count_segments(str(link)) < HEAD_FLOOR < count_segments(str(chain))
        policy = PathPolicy(forbidden_paths=frozenset({str(link)}), access_roots=())
        text = str(link) + "/" + "/".join(["a"] * 100 + ["f.txt"])
        assert world.refusal({"path": text}, policy) is not None
        assert world.refusal({"path": str(world.outside) + "/" + "/".join(["a"] * 100 + ["f.txt"])}, policy) is None

    def test_random_deep_paths_are_never_missed(self, world: World) -> None:
        """Fixed seed: paths 65 to 280 segments deep, in zones 2 to 40 deep, inside or beside them: no miss, no extra refusal."""
        rng = random.Random(20261130)
        misses = extra = 0
        for _ in range(250):
            depth = rng.randint(2, 40)
            zone = self._zone(depth)
            inside = rng.random() < 0.5
            head = zone if inside else [f"qd{index}" for index in range(depth)]
            body = [rng.choice("abc") for _ in range(rng.randint(max(1, 66 - depth), 280 - depth))] + ["f.txt"]
            verdict = world.refusal({"path": "/" + "/".join([*head, *body])}, self._policy(depth))
            misses += inside and verdict is None
            extra += (not inside) and verdict is not None
        assert (misses, extra) == (0, 0)


class TestLargeLeaves:
    def test_a_megabyte_path_is_judged_by_its_end(self, world: World) -> None:
        """1,000,000 segments: read in blocks, never split into a list by the floor's own fold."""
        assert world.keyed("a/" * 1_000_000 + "AGENTS.md") == _HUMAN_ONLY
        assert world.keyed("a/" * 1_000_000 + "notes.txt") is None

    def test_a_megabyte_of_prose_is_skipped_unread(self, world: World) -> None:
        assert world.unkeyed("word " * 200_000) is None
