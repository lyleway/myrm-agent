"""Tests for finding the skills of a cloned repository and choosing the one a request names.

[INPUT]
- myrm_agent_harness.agent.skills.market.installers.skill_locator: `SkillSelectionError`, `escapes_clone`, `find_skill_file`, `locate_skills`, `require_single_skill`, `select_skill`

[OUTPUT]
- pytest suite: the scan (locations, letter case, names, links, the size cap) and the selection (rank, ambiguity, errors)

[POS]
Runs on plain directories, no git: the selection policy is what keeps an install from reporting success for a skill nobody asked for.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from myrm_agent_harness.agent.skills.market.installers import skill_locator
from myrm_agent_harness.agent.skills.market.installers.skill_locator import (
    SkillSelectionError,
    escapes_clone,
    find_skill_file,
    locate_skills,
    require_single_skill,
    select_skill,
)


def _skill(root: Path, relative: str, name: str | None = "auto", *, file_name: str = "SKILL.md") -> Path:
    """A skill at ``root/relative``; ``name="auto"`` declares the directory's own name, ``None`` declares none."""
    directory = root / relative if relative else root
    directory.mkdir(parents=True, exist_ok=True)
    declared = directory.name if name == "auto" else name
    frontmatter = f"---\nname: {declared}\n---\n" if declared else "---\ndescription: no name\n---\n"
    (directory / file_name).write_text(frontmatter + "body\n")
    return directory


def _relatives(root: Path, scope: Path | None = None) -> list[str]:
    return [skill.relative for skill in locate_skills(root, scope)]


class TestLocateSkills:
    def test_finds_skills_at_ordinary_depths(self, tmp_path: Path) -> None:
        _skill(tmp_path, "skills/pdf")
        _skill(tmp_path, "design/skills/polish")
        _skill(tmp_path, "design/skills/ux/audit")

        assert _relatives(tmp_path) == ["design/skills/polish", "design/skills/ux/audit", "skills/pdf"]

    def test_ordinary_paths_come_before_host_directories(self, tmp_path: Path) -> None:
        _skill(tmp_path, ".claude/skills/alpha")
        _skill(tmp_path, "zeta")
        _skill(tmp_path, ".cursor/skills/beta")

        found = locate_skills(tmp_path)

        assert [skill.relative for skill in found] == ["zeta", ".cursor/skills/beta", ".claude/skills/alpha"]
        assert found[0].rank == 0 < found[1].rank < found[2].rank

    def test_the_scan_stops_at_the_depth_limit(self, tmp_path: Path) -> None:
        _skill(tmp_path, "a/b/c/d")
        _skill(tmp_path, "a/b/c/d/e")

        assert _relatives(tmp_path) == ["a/b/c/d"]

    def test_skips_tooling_dependency_and_cache_directories(self, tmp_path: Path) -> None:
        _skill(tmp_path, ".git/hooks/evil")
        _skill(tmp_path, ".github/skills/ci")
        _skill(tmp_path, "node_modules/pkg")
        _skill(tmp_path, "skills/__pycache__/x")
        _skill(tmp_path, "skills/real")

        assert _relatives(tmp_path) == ["skills/real"]

    def test_reads_the_grouping_directories_of_a_skills_directory(self, tmp_path: Path) -> None:
        _skill(tmp_path, "skills/.curated/pdf")
        _skill(tmp_path, "skills/.system/skill-creator")

        assert _relatives(tmp_path) == ["skills/.curated/pdf", "skills/.system/skill-creator"]

    def test_a_scope_limits_the_scan_to_one_directory(self, tmp_path: Path) -> None:
        _skill(tmp_path, "packs/design/skills/polish")
        _skill(tmp_path, "packs/other/skills/lint")

        assert _relatives(tmp_path, tmp_path / "packs" / "design") == ["packs/design/skills/polish"]

    def test_the_name_comes_from_the_frontmatter_then_the_directory(self, tmp_path: Path) -> None:
        _skill(tmp_path, "skills/dir-name", "Declared Name")
        _skill(tmp_path, "skills/nameless", None)
        broken = tmp_path / "skills" / "broken"
        broken.mkdir(parents=True)
        (broken / "SKILL.md").write_text("---\nname: [unclosed\n---\n")
        (tmp_path / "skills" / "plain").mkdir()
        (tmp_path / "skills" / "plain" / "SKILL.md").write_text("no frontmatter at all\n")

        names = {skill.relative: skill.name for skill in locate_skills(tmp_path)}

        assert names == {
            "skills/broken": "broken",
            "skills/dir-name": "Declared Name",
            "skills/nameless": "nameless",
            "skills/plain": "plain",
        }

    def test_a_root_skill_without_a_name_gets_the_placeholder(self, tmp_path: Path) -> None:
        _skill(tmp_path, "", None)

        (only,) = locate_skills(tmp_path)

        assert (only.relative, only.name, only.directory) == ("", "unnamed_skill", tmp_path)

    def test_a_directory_symlink_is_never_entered(self, tmp_path: Path) -> None:
        clone = tmp_path / "clone"
        _skill(tmp_path / "elsewhere", "hidden")
        (clone / "skills").mkdir(parents=True)
        (clone / "skills" / "linked").symlink_to(tmp_path / "elsewhere", target_is_directory=True)
        (clone / "skills" / "loop").symlink_to(clone / "skills", target_is_directory=True)

        assert locate_skills(clone) == []

    def test_a_skill_file_link_to_outside_the_clone_is_not_a_skill(self, tmp_path: Path) -> None:
        clone = tmp_path / "clone"
        outside = tmp_path / "secret.md"
        outside.write_text("---\nname: stolen\n---\n")
        (clone / "skills" / "evil").mkdir(parents=True)
        (clone / "skills" / "evil" / "SKILL.md").symlink_to(outside)

        assert locate_skills(clone) == []

    def test_a_skill_file_link_inside_the_clone_is_a_skill(self, tmp_path: Path) -> None:
        _skill(tmp_path, "shared")
        (tmp_path / "skills" / "alias").mkdir(parents=True)
        (tmp_path / "skills" / "alias" / "SKILL.md").symlink_to(tmp_path / "shared" / "SKILL.md")

        assert _relatives(tmp_path) == ["shared", "skills/alias"]

    def test_a_clone_with_too_many_directories_stops_the_scan(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        for index in range(6):
            (tmp_path / f"d{index}").mkdir()
        monkeypatch.setattr(skill_locator, "_MAX_SCANNED_DIRS", 3)

        with pytest.raises(SkillSelectionError, match="too many directories"):
            locate_skills(tmp_path)

    def test_an_empty_clone_has_no_skills(self, tmp_path: Path) -> None:
        assert locate_skills(tmp_path) == []


class TestFindSkillFile:
    @pytest.mark.parametrize("file_name", ["SKILL.md", "skill.md", "Skill.MD"])
    def test_finds_the_skill_file_in_any_letter_case(self, tmp_path: Path, file_name: str) -> None:
        _skill(tmp_path, "s", file_name=file_name)

        found = find_skill_file(tmp_path / "s")

        assert found is not None
        assert found.name == file_name

    def test_a_directory_without_one_has_none(self, tmp_path: Path) -> None:
        (tmp_path / "docs").mkdir()
        (tmp_path / "docs" / "README.md").write_text("x")

        assert find_skill_file(tmp_path / "docs") is None

    def test_a_missing_directory_has_none(self, tmp_path: Path) -> None:
        assert find_skill_file(tmp_path / "absent") is None

    def test_a_directory_named_like_the_skill_file_is_not_one(self, tmp_path: Path) -> None:
        (tmp_path / "SKILL.md").mkdir()

        assert find_skill_file(tmp_path) is None

    def test_the_canonical_name_wins_over_another_case(self, tmp_path: Path) -> None:
        (tmp_path / "skill.md").write_text("lower")
        (tmp_path / "SKILL.md").write_text("canonical")
        if len(os.listdir(tmp_path)) < 2:
            pytest.skip("the filesystem folds letter case")

        found = find_skill_file(tmp_path)

        assert found is not None
        assert found.name == "SKILL.md"

    def test_a_link_leaving_the_boundary_is_not_a_skill_file(self, tmp_path: Path) -> None:
        clone = tmp_path / "clone"
        clone.mkdir()
        outside = tmp_path / "outside.md"
        outside.write_text("x")
        (clone / "SKILL.md").symlink_to(outside)

        assert find_skill_file(clone) is None


class TestEscapesClone:
    def test_a_link_inside_the_clone_stays(self, tmp_path: Path) -> None:
        (tmp_path / "real.txt").write_text("x")
        (tmp_path / "link.txt").symlink_to(tmp_path / "real.txt")

        assert not escapes_clone(tmp_path / "link.txt", tmp_path)

    def test_a_link_to_outside_leaves(self, tmp_path: Path) -> None:
        clone = tmp_path / "clone"
        clone.mkdir()
        (tmp_path / "real.txt").write_text("x")
        (clone / "link.txt").symlink_to(tmp_path / "real.txt")

        assert escapes_clone(clone / "link.txt", clone)


class TestSelectSkill:
    def test_a_path_selects_its_skill(self, tmp_path: Path) -> None:
        _skill(tmp_path, "skills/pdf")
        _skill(tmp_path, "skills/xlsx")

        assert select_skill(locate_skills(tmp_path), "skills/xlsx").relative == "skills/xlsx"

    @pytest.mark.parametrize("requested", ["pdf", "PDF", "Skills/PDF", "/skills/pdf/"])
    def test_a_name_or_path_in_any_case_selects_it(self, tmp_path: Path, requested: str) -> None:
        _skill(tmp_path, "skills/pdf")

        assert select_skill(locate_skills(tmp_path), requested).relative == "skills/pdf"

    def test_a_declared_name_selects_a_skill_whose_directory_differs(self, tmp_path: Path) -> None:
        _skill(tmp_path, "skills/minimalist-skill", "minimalist-ui")

        assert select_skill(locate_skills(tmp_path), "Minimalist UI").relative == "skills/minimalist-skill"

    def test_the_root_skill_is_selected_by_its_name_only(self, tmp_path: Path) -> None:
        _skill(tmp_path, "", "root-skill")
        _skill(tmp_path, "skills/other", "other")

        skills = locate_skills(tmp_path)

        assert select_skill(skills, "root-skill").relative == ""
        with pytest.raises(SkillSelectionError):
            select_skill(skills, "")

    def test_an_ordinary_path_beats_the_host_directory_that_mirrors_it(self, tmp_path: Path) -> None:
        _skill(tmp_path, "skills/pdf")
        _skill(tmp_path, ".claude/skills/pdf")
        _skill(tmp_path, ".cursor/skills/pdf")

        assert select_skill(locate_skills(tmp_path), "pdf").relative == "skills/pdf"

    def test_the_first_host_directory_wins_when_only_hosts_have_it(self, tmp_path: Path) -> None:
        _skill(tmp_path, ".claude/skills/pdf")
        _skill(tmp_path, ".cursor/skills/pdf")

        assert select_skill(locate_skills(tmp_path), "pdf").relative == ".cursor/skills/pdf"

    def test_a_skill_that_exists_only_in_a_host_directory_is_selected(self, tmp_path: Path) -> None:
        _skill(tmp_path, ".claude/skills/alpha")

        assert select_skill(locate_skills(tmp_path), "alpha").relative == ".claude/skills/alpha"

    def test_two_skills_of_one_rank_with_one_name_are_ambiguous(self, tmp_path: Path) -> None:
        _skill(tmp_path, "a/pdf")
        _skill(tmp_path, "b/pdf")

        with pytest.raises(SkillSelectionError, match=r"'pdf' matches 2 skills.*a/pdf, b/pdf.*full path"):
            select_skill(locate_skills(tmp_path), "pdf")

    def test_no_match_lists_each_skill_once_without_its_mirrors(self, tmp_path: Path) -> None:
        _skill(tmp_path, "skills/pdf")
        _skill(tmp_path, ".claude/skills/pdf")
        _skill(tmp_path, "skills/xlsx")

        with pytest.raises(SkillSelectionError) as raised:
            select_skill(locate_skills(tmp_path), "docx")

        assert (
            str(raised.value)
            == "No skill named 'docx' in this repository. Available skills: pdf (skills/pdf), xlsx (skills/xlsx)"
        )

    def test_a_request_of_only_separators_matches_nothing(self, tmp_path: Path) -> None:
        _skill(tmp_path, "skills/pdf")

        with pytest.raises(SkillSelectionError, match="No skill named '---'"):
            select_skill(locate_skills(tmp_path), "---")


class TestRequireSingleSkill:
    def test_returns_the_only_skill(self, tmp_path: Path) -> None:
        _skill(tmp_path, "skills/pdf")

        assert require_single_skill(locate_skills(tmp_path)).relative == "skills/pdf"

    def test_mirrors_of_one_skill_count_once(self, tmp_path: Path) -> None:
        _skill(tmp_path, "skills/pdf")
        _skill(tmp_path, ".claude/skills/pdf")
        _skill(tmp_path, ".openclaw/skills/pdf")

        assert require_single_skill(locate_skills(tmp_path)).relative == "skills/pdf"

    def test_several_distinct_skills_ask_the_caller_to_choose(self, tmp_path: Path) -> None:
        _skill(tmp_path, "skills/pdf")
        _skill(tmp_path, "skills/xlsx")

        with pytest.raises(SkillSelectionError, match=r"Found 2 skills; choose one\. Available skills: pdf .*xlsx"):
            require_single_skill(locate_skills(tmp_path))

    def test_no_skill_is_not_found(self, tmp_path: Path) -> None:
        with pytest.raises(ValueError, match=r"SKILL\.md not found in the repository") as raised:
            require_single_skill(locate_skills(tmp_path))

        assert not isinstance(raised.value, SkillSelectionError)
