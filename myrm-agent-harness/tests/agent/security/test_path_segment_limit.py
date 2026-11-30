"""The entry guard of ``check_path_policy``: typed path text names at most 64 segments (PTC repair roadmap R0).

The guard is a CPU bound decided on the text, before any resolution; it is no judgement of where the path points, so
the allow-always guard (`protected_instruction_file_target`) deliberately has no second entry of its own.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from myrm_agent_harness.agent.middlewares.approval._allow_always import protected_instruction_file_target
from myrm_agent_harness.agent.security import checks
from myrm_agent_harness.agent.security.checks import check_path_policy
from myrm_agent_harness.agent.security.types import PathPolicy, PermissionAction
from myrm_agent_harness.core.security.path import MAX_PATH_SEGMENTS
from tests.support.floor_hits import floor_hit_count

_KIND = "path_segments_over_limit"
_REFUSAL = f"Path names more than {MAX_PATH_SEGMENTS} segments, too deep to check"


def _typed(segments: int, *, separator: str = "/", tail: str = "x.txt") -> str:
    """Typed text naming exactly ``segments`` segments, the last of them ``tail``."""
    return separator.join(["a"] * (segments - 1) + [tail])


@pytest.fixture
def resolutions(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The texts the gate resolved; a refusal must leave this empty."""
    seen: list[str] = []
    real = checks.opened_path

    def spy(raw: str, workspace_root: str | None) -> str | None:
        seen.append(raw)
        return real(raw, workspace_root)

    monkeypatch.setattr(checks, "opened_path", spy)
    return seen


class TestSegmentLimit:
    def test_the_64th_segment_passes_and_the_65th_is_refused_unresolved(
        self, tmp_path: Path, resolutions: list[str]
    ) -> None:
        policy = PathPolicy(forbidden_paths=(), access_roots=())
        before = floor_hit_count(_KIND)

        allowed = check_path_policy(_typed(MAX_PATH_SEGMENTS), policy, str(tmp_path), require_write=True)
        assert allowed == (PermissionAction.ALLOW, "")
        assert len(resolutions) == 1
        assert floor_hit_count(_KIND) == before

        refused = check_path_policy(_typed(MAX_PATH_SEGMENTS + 1), policy, str(tmp_path), require_write=True)
        assert refused == (PermissionAction.DENY, _REFUSAL)
        assert len(resolutions) == 1, "a refused text must not reach the resolution it guards"
        assert floor_hit_count(_KIND) == before + 1

    def test_both_separators_count(self, tmp_path: Path) -> None:
        policy = PathPolicy(forbidden_paths=(), access_roots=())
        assert check_path_policy(_typed(MAX_PATH_SEGMENTS, separator="\\"), policy, str(tmp_path))[0] != (
            PermissionAction.DENY
        )
        assert check_path_policy(_typed(MAX_PATH_SEGMENTS + 1, separator="\\"), policy, str(tmp_path)) == (
            PermissionAction.DENY,
            _REFUSAL,
        )
        mixed = "a/b\\" * (MAX_PATH_SEGMENTS // 2) + "c"
        assert check_path_policy(mixed, policy, str(tmp_path)) == (PermissionAction.DENY, _REFUSAL)

    def test_a_leading_separator_and_empty_segments_are_not_segments(self, tmp_path: Path) -> None:
        policy = PathPolicy(forbidden_paths=(), access_roots=())
        before = floor_hit_count(_KIND)
        leading = "/" + _typed(MAX_PATH_SEGMENTS)
        doubled = "//".join(["a"] * MAX_PATH_SEGMENTS)
        for text in (leading, doubled):
            assert check_path_policy(text, policy, str(tmp_path))[1] != _REFUSAL
        assert floor_hit_count(_KIND) == before

    def test_the_refusal_is_a_deny_for_every_caller_and_names_no_parameter_text(self, tmp_path: Path) -> None:
        text = _typed(MAX_PATH_SEGMENTS + 1, tail="AGENTS.md")
        action, reason = check_path_policy(text, PathPolicy(forbidden_paths=(), access_roots=()), str(tmp_path))
        assert action is PermissionAction.DENY
        assert reason == _REFUSAL and "AGENTS" not in reason


class TestNoSecondEntryInTheAllowAlwaysGuard:
    """``protected_instruction_file_target`` judges names, not depth: a deep benign path is no protected target."""

    def test_a_65_segment_benign_text_is_no_target_and_counts_nothing(self) -> None:
        before = floor_hit_count(_KIND)
        assert protected_instruction_file_target("write_file", {"path": _typed(MAX_PATH_SEGMENTS + 1)}) is None
        assert floor_hit_count(_KIND) == before

    def test_a_65_segment_protected_file_is_still_the_target(self) -> None:
        deep = _typed(MAX_PATH_SEGMENTS + 1, tail="AGENTS.md")
        assert protected_instruction_file_target("write_file", {"path": deep}) == deep
