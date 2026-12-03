"""Tests for where the market looks for skills inside a repository and how a requested name is compared.

[INPUT]
- myrm_agent_harness.agent.skills.market.skill_paths: `HOST_SKILL_DIRS`, `MAX_SKILL_DEPTH`, `may_enter_dir`, `skill_dir_rank`, `skill_directories`, `skill_key`
- myrm_agent_harness.backends.skills.workspace_dirs: `WORKSPACE_SKILL_DIRS`

[OUTPUT]
- pytest suite: ranks of ordinary and host skill directories, the dot-directory and depth rules, the tree scan and the name comparison

[POS]
Pins the pure path policy that the clone walk and the GitHub tree scan share, so the two cannot drift apart.
"""

from __future__ import annotations

import pytest

from myrm_agent_harness.agent.skills.market.skill_paths import (
    HOST_SKILL_DIRS,
    MAX_SKILL_DEPTH,
    may_enter_dir,
    skill_dir_rank,
    skill_directories,
    skill_key,
)
from myrm_agent_harness.backends.skills.workspace_dirs import WORKSPACE_SKILL_DIRS


class TestHostSkillDirs:
    def test_the_workspace_directories_come_first_then_openclaw(self) -> None:
        assert (*WORKSPACE_SKILL_DIRS, ".openclaw/skills") == HOST_SKILL_DIRS

    def test_the_workspace_loader_reads_the_directories_the_market_scans(self) -> None:
        # One definition: a skill the market installs from a host directory is one the workspace loader reads there.
        assert set(WORKSPACE_SKILL_DIRS) <= set(HOST_SKILL_DIRS)


class TestSkillDirRank:
    @pytest.mark.parametrize("parts", [(), ("skills",), ("skills", "pdf"), ("a", "b", "c", "d")])
    def test_ordinary_paths_rank_zero(self, parts: tuple[str, ...]) -> None:
        assert skill_dir_rank(parts) == 0

    def test_a_path_deeper_than_the_limit_is_not_a_location(self) -> None:
        assert skill_dir_rank(("a",) * MAX_SKILL_DEPTH) == 0
        assert skill_dir_rank(("a",) * (MAX_SKILL_DEPTH + 1)) is None

    def test_a_host_directory_ranks_by_its_position(self) -> None:
        for index, host in enumerate(HOST_SKILL_DIRS):
            assert skill_dir_rank((*host.split("/"), "alpha")) == index + 1

    def test_depth_below_a_host_directory_is_counted_from_it(self) -> None:
        host = (".claude", "skills")

        assert skill_dir_rank((*host, *("d",) * MAX_SKILL_DEPTH)) is not None
        assert skill_dir_rank((*host, *("d",) * (MAX_SKILL_DEPTH + 1))) is None

    def test_the_depth_limit_can_be_lifted(self) -> None:
        assert skill_dir_rank(("a",) * 12, max_depth=None) == 0

    @pytest.mark.parametrize(
        "parts", [(".git",), (".github", "skills"), (".claude", "commands"), ("a", ".hidden", "b")]
    )
    def test_repository_tooling_directories_are_not_locations(self, parts: tuple[str, ...]) -> None:
        assert skill_dir_rank(parts) is None

    @pytest.mark.parametrize("group", [".curated", ".system"])
    def test_a_grouping_directory_is_a_location_only_inside_skills(self, group: str) -> None:
        assert skill_dir_rank(("skills", group, "pdf")) == 0
        assert skill_dir_rank((group, "pdf")) is None
        assert skill_dir_rank(("other", group, "pdf")) is None

    @pytest.mark.parametrize(
        "parts", [("node_modules", "pkg"), ("skills", "__pycache__"), (".claude", "skills", "node_modules")]
    )
    def test_dependency_and_cache_directories_are_skipped(self, parts: tuple[str, ...]) -> None:
        assert skill_dir_rank(parts) is None


class TestMayEnterDir:
    @pytest.mark.parametrize(
        "parts", [("skills",), (".claude",), (".myrm",), (".claude", "skills"), (".claude", "skills", "alpha")]
    )
    def test_enters_locations_and_the_first_segment_of_a_host_directory(self, parts: tuple[str, ...]) -> None:
        assert may_enter_dir(parts)

    @pytest.mark.parametrize("parts", [(".git",), (".github",), (".claude", "commands"), ("node_modules",)])
    def test_does_not_enter_tooling_directories(self, parts: tuple[str, ...]) -> None:
        assert not may_enter_dir(parts)


class TestSkillKey:
    @pytest.mark.parametrize("name", ["Frontend Design", "frontend_design", "frontend-design", "--FRONTEND__design--"])
    def test_case_and_separators_do_not_matter(self, name: str) -> None:
        assert skill_key(name) == "frontend-design"

    def test_a_longer_name_is_a_different_name(self) -> None:
        assert skill_key("pdf") != skill_key("pdf-tools")

    def test_non_latin_names_are_kept(self) -> None:
        assert skill_key("设计 技能") == "设计-技能"

    def test_a_name_of_only_separators_is_empty(self) -> None:
        assert skill_key("!!! ___") == ""


class TestSkillDirectories:
    def test_lists_directories_that_hold_a_skill_file_in_any_letter_case(self) -> None:
        paths = ["skills/a/SKILL.md", "skills/b/skill.md", "skills/c/Skill.MD", "skills/d/README.md", "SKILL.md.bak"]

        assert skill_directories(paths) == ["skills/a", "skills/b", "skills/c"]

    def test_an_agent_definition_marks_a_directory_too(self) -> None:
        assert skill_directories(["agents/x/agent.yaml", "agents/y/agent.yml", "agents/z/agent.json"]) == [
            "agents/x",
            "agents/y",
        ]

    def test_the_repository_root_is_a_directory_named_by_the_empty_string(self) -> None:
        assert skill_directories(["SKILL.md", "src/main.py"]) == [""]

    def test_ordinary_paths_come_before_host_directories_in_host_order(self) -> None:
        paths = [".claude/skills/c/SKILL.md", ".cursor/skills/b/SKILL.md", "z/SKILL.md", "a/SKILL.md"]

        assert skill_directories(paths) == ["a", "z", ".cursor/skills/b", ".claude/skills/c"]

    def test_tooling_directories_are_dropped(self) -> None:
        paths = [".git/SKILL.md", ".github/skills/x/SKILL.md", "node_modules/p/SKILL.md", "skills/ok/SKILL.md"]

        assert skill_directories(paths) == ["skills/ok"]

    def test_a_scope_keeps_only_its_own_subtree(self) -> None:
        paths = ["skills/a/SKILL.md", "skills/b/SKILL.md", "other/c/SKILL.md", "skills-extra/d/SKILL.md"]

        assert skill_directories(paths, scope="skills") == ["skills/a", "skills/b"]

    def test_a_scope_that_is_itself_the_skill_directory(self) -> None:
        assert skill_directories(["skills/a/SKILL.md", "skills/a/refs/SKILL.md"], scope="skills/a") == [
            "skills/a",
            "skills/a/refs",
        ]

    def test_depth_is_not_limited(self) -> None:
        deep = "/".join(["d"] * 9)

        assert skill_directories([f"{deep}/SKILL.md"]) == [deep]

    def test_mirrors_are_dropped_by_directory_name(self) -> None:
        paths = [
            ".claude/skills/pdf/SKILL.md",
            "plugin/skills/pdf/SKILL.md",
            ".codex/skills/PDF/SKILL.md",
            ".claude/skills/other/SKILL.md",
        ]

        assert skill_directories(paths) == ["plugin/skills/pdf", ".claude/skills/other"]

    def test_two_skills_of_one_name_at_ordinary_paths_both_stay(self) -> None:
        assert skill_directories(["a/pdf/SKILL.md", "b/pdf/SKILL.md"]) == ["a/pdf", "b/pdf"]

    def test_a_skill_file_listed_twice_is_one_directory(self) -> None:
        assert skill_directories(["skills/a/SKILL.md", "skills/a/skill.md"]) == ["skills/a"]
