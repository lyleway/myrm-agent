"""What a text spells: zero truncation, prechecks, spellings, protected names and the 27 patterns.

Every case is a text the floor must refuse whatever its length, with the benign twin of the same shape that must pass,
because a guard that refuses long text, or text with ``..``, would be as wrong as one that lets it through.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from myrm_agent_harness.agent.security.path_security import (
    EXECUTABLE_GIT_METADATA_PATTERNS,
    MAX_PATH_LENGTH,
    PROTECTED_INSTRUCTION_PATTERNS,
)
from tests.agent.security.path_floor.conftest import World
from tests.support.floor_hits import floor_hit_count

_FORBIDDEN = "Path policy violation: Path in forbidden zone"
_HUMAN_ONLY = (
    "Path policy violation: protected instruction files and git hook or config files can only be changed by the user, "
    "not from a script"
)
_NETWORK = "Path policy violation: network share and NT namespace paths are not accessible"
_UNRESOLVABLE = "Path policy violation: a path holds a NUL byte or an unpaired surrogate and names no file"


def _instance(pattern: str) -> str:
    """A concrete path the pattern matches: a ``**`` is ``sub`` inside the pattern and ``file`` at its end."""
    parts = pattern.split("/")
    return "/".join(
        ("file" if index == len(parts) - 1 else "sub") if part == "**" else part for index, part in enumerate(parts)
    )


_PATTERNS = (*PROTECTED_INSTRUCTION_PATTERNS, *EXECUTABLE_GIT_METADATA_PATTERNS)


class TestZeroTruncation:
    """No prefix of a text stands for the whole text: the end of a long path decides as much as its start."""

    @pytest.mark.parametrize(
        "name",
        ["K1", "K4", "wsA", "wsHook", "wsHookPrefixed"],
    )
    def test_a_path_whose_decisive_part_lies_past_the_first_4096_characters_is_refused(
        self, world: World, name: str
    ) -> None:
        texts = {
            "K1": "/" + "./" * 2100 + "etc/passwd",
            "K4": f"{world.workspace}/my dir/" + "a/" * 1500 + "../" * 1600 + "etc/passwd",
            "wsA": "a/" * 2050 + "AGENTS.md",
            "wsHook": "a/" * 2050 + ".git/hooks/pre-commit",
            "wsHookPrefixed": "/workspace/" + "a/" * 2050 + ".git/hooks/pre-commit",
        }
        text = texts[name]
        assert len(text) > MAX_PATH_LENGTH
        assert world.keyed(text) is not None
        assert world.unkeyed(text) is not None

    def test_the_same_shapes_with_a_benign_end_pass(self, world: World) -> None:
        for text in (
            "/" + "./" * 2100 + "tmp/data.csv",
            "a/" * 2050 + "notes.txt",
            "/workspace/" + "a/" * 2050 + "docs/readme.md",
        ):
            assert len(text) > MAX_PATH_LENGTH
            assert world.keyed(text) is None, text[-40:]

    @pytest.mark.parametrize("segments", [1000, 2050, 3000])
    def test_a_path_of_thousands_of_segments_is_refused_when_it_ends_in_a_protected_file(
        self, world: World, segments: int
    ) -> None:
        assert world.keyed("a/" * segments + ".git/hooks/pre-commit") == _HUMAN_ONLY
        assert world.keyed("/workspace/" + "a/" * segments + "AGENTS.md") == _HUMAN_ONLY


class TestPrechecks:
    """P1 first, then once, before any reading: a spelling no reading can make safe is refused at any length."""

    @pytest.mark.parametrize(
        ("text", "message"),
        [
            ("\\\\server\\share\\" + "a\\" * 70, _NETWORK),  # a UNC path of 70 segments
            ("\\\\server\\share\\" + "a\\" * 2100, _NETWORK),  # a UNC path past 4096 characters
            ("\\\\.\\pipe\\" + "a\\" * 2100, _NETWORK),  # a device pipe path past 4096 characters
            ("a/" * 2100 + "x\x00y", _UNRESOLVABLE),  # NUL past 4096 characters
            ("a/" * 1100 + "x\x00y/" + "b/" * 1100 + "z", _UNRESOLVABLE),  # NUL in the middle
            ("a/" * 1100 + "\ud800/" + "b/" * 1100 + "z", _UNRESOLVABLE),  # a lone surrogate in the middle
            ("a\x00b", _UNRESOLVABLE),
            ("\ud800", _UNRESOLVABLE),
        ],
    )
    def test_each_is_refused_at_any_length(self, world: World, text: str, message: str) -> None:
        assert world.keyed(text) == message

    @pytest.mark.parametrize("text", ["\\\\server\\share\\" + "a\\" * 2100, "\\\\.\\pipe\\" + "a\\" * 2100, "\\x\x00y"])
    def test_a_precheck_that_starts_like_a_path_is_refused_under_no_key_too(self, world: World, text: str) -> None:
        assert world.unkeyed(text) is not None

    def test_a_url_with_a_nul_escape_is_refused_by_the_url_rules(self, world: World) -> None:
        assert world.keyed("file:///tmp/a%00.txt") is not None

    def test_the_same_shapes_without_the_defect_pass(self, world: World) -> None:
        for text in ("a/" * 2100 + "xy", "a/" * 1100 + "x/" + "b/" * 1100 + "z", "a/" * 70 + "z"):
            assert world.keyed(text) is None, len(text)

    @pytest.mark.parametrize(
        "text", ["//./NUL", "//?/C:/Windows/win.ini", "//?/etc/passwd", "//?/UNC/host/share", "/\\./NUL"]
    )
    def test_device_namespace_spellings_are_refused_keyed_and_unkeyed(self, world: World, text: str) -> None:
        assert world.keyed(text) is not None
        assert world.unkeyed(text) is not None

    def test_a_double_slash_that_is_no_device_namespace_is_an_ordinary_path(self, world: World) -> None:
        assert world.keyed("//tmp/x") is None


class TestSpellings:
    def test_a_home_path_hidden_behind_a_thousand_parent_steps_is_refused(
        self, world: World, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """More than 4096 characters, so the lexical reading is the only one that sees ``.ssh``."""
        home = world.root / "home" / "u"
        (home / ".ssh").mkdir(parents=True)
        monkeypatch.setenv("HOME", str(home))
        policy = world.policy.__class__(forbidden_paths=world.policy.forbidden_paths | {str(home / ".ssh")})
        text = "~/" + "a/../" * 1000 + "../" + "u/.ssh/id_rsa"
        assert len(text) > MAX_PATH_LENGTH
        assert (world.refusal({"path": text}, policy) or "").startswith(_FORBIDDEN)
        assert world.refusal({"path": "~/" + "a/../" * 1000 + "../" + "u/notes.txt"}, policy) is None

    def test_a_path_that_climbs_out_of_the_workspace_into_a_zone_is_refused(self, world: World) -> None:
        """The spelling is read from ``spelled_path``, so ``/workspace`` is the workspace directory."""
        text = "/workspace/" + "a/../" * 1000 + "../zone/secret.txt"
        assert len(text) > MAX_PATH_LENGTH
        assert (world.keyed(text) or "").startswith(_FORBIDDEN)
        assert world.keyed("/workspace/" + "a/../" * 1000 + "../out/notes.txt") is None

    @pytest.mark.skipif(sys.platform == "win32", reason="the workspace alias is a POSIX spelling here")
    def test_the_container_alias_and_the_workspace_directory_are_one_place(self, world: World) -> None:
        (world.workspace / "AGENTS.md").write_text("x")
        assert world.keyed("/workspace/AGENTS.md") == _HUMAN_ONLY
        assert world.keyed(str(world.workspace / "AGENTS.md")) == _HUMAN_ONLY


class TestProtectedFiles:
    @pytest.mark.parametrize("pattern", _PATTERNS)
    def test_each_of_the_27_patterns_refuses_a_path_it_matches_keyed_and_unkeyed(
        self, world: World, pattern: str
    ) -> None:
        text = _instance(pattern)
        assert world.keyed(text) == _HUMAN_ONLY, text
        assert world.unkeyed(text) == _HUMAN_ONLY, text

    @pytest.mark.parametrize(
        "text",
        [
            "repo:CLAUDE.md",
            "docs/AGENTS.md.bak",
            ".github/workflows/x.yml",
            "docs/readme.md",
            "AGENTS.mdx",
            "my.git/hooks.txt",
            "cursor/rules.txt",
        ],
    )
    def test_a_near_miss_of_a_pattern_is_not_refused(self, world: World, text: str) -> None:
        assert world.keyed(text) is None
        assert world.unkeyed(text) is None

    @pytest.mark.parametrize("pattern", _PATTERNS)
    @pytest.mark.parametrize("filler", ["a/", "./", "//", "b/../", "a b/"])
    def test_filling_the_front_changes_no_verdict(self, world: World, pattern: str, filler: str) -> None:
        assert world.keyed(filler * 80 + _instance(pattern)) == _HUMAN_ONLY

    @pytest.mark.parametrize("pattern", [p for p in _PATTERNS if p.endswith("/**")])
    @pytest.mark.parametrize("filler", ["a/", "b/../"])
    def test_filling_both_sides_of_a_protected_directory_changes_no_verdict(
        self, world: World, pattern: str, filler: str
    ) -> None:
        assert world.keyed(filler * 80 + _instance(pattern) + "/" + filler * 80 + "x") == _HUMAN_ONLY

    def test_a_case_or_unicode_respelling_of_a_name_is_the_same_name(self, world: World) -> None:
        for text in ("agents.md", "Agents.MD", ".GIT/Hooks/pre-commit", "docs/.Cursor/Rules/a.mdc"):
            assert world.keyed(text) == _HUMAN_ONLY, text

    def test_the_refusal_names_no_part_of_the_text_it_judged(self, world: World) -> None:
        secret = "very-private-project-name"
        refusal = world.keyed(f"{secret}/AGENTS.md")
        assert refusal == _HUMAN_ONLY and secret not in refusal


class TestUrlLeavesAndProse:
    def test_a_link_to_a_protected_file_is_refused_without_an_exemption(self, world: World) -> None:
        """A URL leaf that ends in a protected name is refused like the path: the call is refused, with the reason said."""
        assert world.unkeyed("https://example.com/org/repo/blob/main/AGENTS.md") == _HUMAN_ONLY

    @pytest.mark.parametrize(
        "text", ["hello world", "Update docs/AGENTS.md", "see /etc/passwd for details", "a" * 10_000]
    )
    def test_prose_under_no_key_is_not_judged(self, world: World, text: str) -> None:
        assert world.unkeyed(text) is None

    def test_the_same_prose_under_a_path_key_is_judged_as_the_path_it_is(self, world: World) -> None:
        assert world.keyed("Update docs/AGENTS.md") == _HUMAN_ONLY
        assert world.keyed("hello world") is None

    def test_an_arbitrary_benign_call_passes(self, world: World, tmp_path: Path) -> None:
        params: dict[str, object] = {
            "query": "how to cancel a subscription",
            "limit": 10,
            "options": {"lang": "en", "tags": ["a", "b"], "nested": [{"id": "550e8400-e29b-41d4-a716-446655440000"}]},
            "path": "reports/q1.csv",
            "url": "https://example.com/page?x=1",
        }
        assert world.refusal(params) is None
        before = floor_hit_count("budget_exhausted")
        assert world.refusal({"ids": [f"id{index}" for index in range(1000)]}) is None
        assert floor_hit_count("budget_exhausted") == before
