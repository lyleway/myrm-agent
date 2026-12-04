"""Unit tests for the git skill installer.

[INPUT]
- myrm_agent_harness.agent.skills.market.installers.git_installer

[OUTPUT]
- pytest suite covering skill directory resolution (a request names one skill, or the install fails and says what the
  repository holds), file collection, frontmatter parsing, the clone command line, and clone/extract failure paths.
  The git clone itself is stubbed, so no network or subprocess runs. The walk, the
  symlink policy and the size limits are in test_git_installer_collection.py; the scan is in test_skill_locator.py.

[POS]
myrm-agent-harness/tests/agent/skills/market/installers/test_installers.py
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from myrm_agent_harness.agent.skills.market.installers.git_installer import GitInstaller, GitUnavailableError
from myrm_agent_harness.agent.skills.market.installers.skill_locator import SkillSelectionError, parse_skill_md_metadata

SKILL_MD = b"---\nname: Alpha\ndescription: does alpha\n---\n# Alpha\n"


def _make_skill(root: Path, rel: str, *, name: str = "Alpha", body: bytes = b"") -> Path:
    skill_dir = root / rel
    skill_dir.mkdir(parents=True, exist_ok=True)
    (skill_dir / "SKILL.md").write_bytes(f"---\nname: {name}\ndescription: d\n---\n# body\n".encode())
    if body:
        (skill_dir / "data.txt").write_bytes(body)
    return skill_dir


_SPAWN = "myrm_agent_harness.agent.skills.market.installers.git_installer.asyncio.create_subprocess_exec"


async def _clone_argv(
    target: Path, *, url: str = "https://example.invalid/x.git", ref: str | None = None
) -> tuple[str, ...]:
    """Run ``_git_clone`` against a stubbed process and return the command line it spawned."""
    proc = MagicMock()
    proc.communicate = AsyncMock(return_value=(b"", b""))
    proc.returncode = 0
    with patch(_SPAWN, new=AsyncMock(return_value=proc)) as spawn:
        await GitInstaller()._git_clone(url, target, ref=ref)
    assert spawn.await_args is not None
    return tuple(spawn.await_args.args)


class TestResolveSkillDir:
    def test_no_subdirectory_uses_the_root_skill(self, tmp_path: Path) -> None:
        _make_skill(tmp_path, ".")
        _make_skill(tmp_path, "skills/nested", name="Nested")

        assert GitInstaller._resolve_skill_dir(tmp_path, None) == tmp_path

    def test_no_subdirectory_uses_the_only_skill_of_the_repository(self, tmp_path: Path) -> None:
        _make_skill(tmp_path, "skills/pdf")

        assert GitInstaller._resolve_skill_dir(tmp_path, None) == tmp_path / "skills" / "pdf"

    def test_no_subdirectory_with_several_skills_asks_which_one(self, tmp_path: Path) -> None:
        _make_skill(tmp_path, "skills/pdf", name="pdf")
        _make_skill(tmp_path, "skills/xlsx", name="xlsx")

        with pytest.raises(SkillSelectionError, match=r"Found 2 skills.*pdf \(skills/pdf\), xlsx \(skills/xlsx\)"):
            GitInstaller._resolve_skill_dir(tmp_path, None)

    def test_no_subdirectory_without_skills_is_not_found(self, tmp_path: Path) -> None:
        with pytest.raises(ValueError, match=r"SKILL\.md not found"):
            GitInstaller._resolve_skill_dir(tmp_path, None)

    def test_exact_path_wins(self, tmp_path: Path) -> None:
        _make_skill(tmp_path, "skills/pdf", name="pdf")
        _make_skill(tmp_path, "other/skills/pdf", name="pdf")

        assert GitInstaller._resolve_skill_dir(tmp_path, "skills/pdf") == tmp_path / "skills/pdf"

    def test_matches_by_directory_name(self, tmp_path: Path) -> None:
        _make_skill(tmp_path, "nested/deep/pdf")

        assert GitInstaller._resolve_skill_dir(tmp_path, "pdf") == tmp_path / "nested" / "deep" / "pdf"

    def test_matches_by_the_name_the_skill_declares(self, tmp_path: Path) -> None:
        # The directory is called minimalist-skill, the skill minimalist-ui: skills.sh lists it by the latter.
        _make_skill(tmp_path, "skills/minimalist-skill", name="minimalist-ui")
        _make_skill(tmp_path, "skills/taste", name="design-taste")

        assert GitInstaller._resolve_skill_dir(tmp_path, "minimalist-ui") == tmp_path / "skills" / "minimalist-skill"

    @pytest.mark.parametrize(
        "requested", ["frontend-design", "Frontend Design", "FRONTEND_DESIGN", "skills/Frontend-Design"]
    )
    def test_matching_ignores_letter_case_and_separators(self, tmp_path: Path, requested: str) -> None:
        _make_skill(tmp_path, "skills/fd", name="Frontend Design")

        assert GitInstaller._resolve_skill_dir(tmp_path, requested) == tmp_path / "skills" / "fd"

    def test_a_name_that_matches_nothing_is_an_error_even_with_one_skill_left(self, tmp_path: Path) -> None:
        # The upstream moved minimalist-ui away; the one skill that remains must not be installed in its place.
        _make_skill(tmp_path, "skills/taste", name="design-taste-frontend")

        with pytest.raises(
            SkillSelectionError, match=r"No skill named 'minimalist-ui'.*design-taste-frontend \(skills/taste\)"
        ):
            GitInstaller._resolve_skill_dir(tmp_path, "minimalist-ui")

    def test_a_longer_directory_name_is_not_a_match(self, tmp_path: Path) -> None:
        _make_skill(tmp_path, "skills/pdf-tools", name="pdf-tools")

        with pytest.raises(SkillSelectionError, match="No skill named 'pdf'"):
            GitInstaller._resolve_skill_dir(tmp_path, "pdf")

    def test_the_error_names_what_the_repository_holds(self, tmp_path: Path) -> None:
        for index in range(25):
            _make_skill(tmp_path, f"skills/s{index:02d}", name=f"s{index:02d}")

        with pytest.raises(SkillSelectionError) as raised:
            GitInstaller._resolve_skill_dir(tmp_path, "absent")

        message = str(raised.value)
        assert "s00 (skills/s00)" in message
        assert "and 5 more" in message

    def test_an_empty_repository_has_nothing_to_choose_from(self, tmp_path: Path) -> None:
        with pytest.raises(SkillSelectionError, match="The repository contains no skills"):
            GitInstaller._resolve_skill_dir(tmp_path, "absent")

    def test_two_skills_with_one_name_are_ambiguous(self, tmp_path: Path) -> None:
        _make_skill(tmp_path, "skills/pdf", name="pdf")
        _make_skill(tmp_path, "tools/pdf", name="pdf")

        with pytest.raises(SkillSelectionError, match=r"matches 2 skills.*skills/pdf, tools/pdf"):
            GitInstaller._resolve_skill_dir(tmp_path, "pdf")

    def test_a_directory_without_skill_md_resolves_to_its_only_skill(self, tmp_path: Path) -> None:
        _make_skill(tmp_path, "packs/design/skills/polish", name="polish")
        _make_skill(tmp_path, "packs/other/skills/lint", name="lint")

        assert GitInstaller._resolve_skill_dir(tmp_path, "packs/design") == tmp_path / "packs/design/skills/polish"

    def test_a_directory_without_skill_md_and_several_skills_asks_which_one(self, tmp_path: Path) -> None:
        _make_skill(tmp_path, "skills/a", name="a")
        _make_skill(tmp_path, "skills/b", name="b")

        with pytest.raises(SkillSelectionError, match="Found 2 skills"):
            GitInstaller._resolve_skill_dir(tmp_path, "skills")

    def test_a_plain_directory_does_not_hide_a_skill_of_that_name_elsewhere(self, tmp_path: Path) -> None:
        (tmp_path / "docs").mkdir()
        _make_skill(tmp_path, "skills/docs", name="docs")

        assert GitInstaller._resolve_skill_dir(tmp_path, "docs") == tmp_path / "skills" / "docs"

    def test_ignores_git_internal_candidates(self, tmp_path: Path) -> None:
        (tmp_path / ".git").mkdir()
        (tmp_path / ".git" / "SKILL.md").write_bytes(SKILL_MD)
        _make_skill(tmp_path, "real", name="real")

        with pytest.raises(SkillSelectionError, match=r"No skill named 'Alpha'.*real \(real\)"):
            GitInstaller._resolve_skill_dir(tmp_path, "Alpha")


class TestCollectSkillFiles:
    def test_collects_files_and_metadata(self, tmp_path: Path) -> None:
        skill_dir = _make_skill(tmp_path, "pdf", body=b"payload")
        result = GitInstaller()._collect_skill_files(skill_dir)
        assert result.name == "Alpha"
        assert result.description == "d"
        assert set(result.files) == {"SKILL.md", "data.txt"}
        assert result.files["data.txt"] == b"payload"

    def test_a_wrapper_directory_is_not_searched_for_a_skill(self, tmp_path: Path) -> None:
        wrapper = tmp_path / "wrapper"
        _make_skill(wrapper, "inner")
        (wrapper / "readme.md").write_bytes(b"ignored")

        with pytest.raises(ValueError, match=r"SKILL\.md not found"):
            GitInstaller()._collect_skill_files(wrapper)

    def test_missing_skill_md_raises(self, tmp_path: Path) -> None:
        (tmp_path / "nothing").mkdir()
        with pytest.raises(ValueError, match=r"SKILL\.md not found"):
            GitInstaller()._collect_skill_files(tmp_path / "nothing")

    def test_missing_frontmatter_falls_back_to_dir_name(self, tmp_path: Path) -> None:
        skill_dir = tmp_path / "plain"
        skill_dir.mkdir()
        (skill_dir / "SKILL.md").write_bytes(b"no frontmatter here")
        (skill_dir / "file.txt").write_bytes(b"x")
        result = GitInstaller()._collect_skill_files(skill_dir)
        # SKILL.md 存在但无 frontmatter：名称回退为占位符
        assert result.name == "unnamed_skill"
        assert result.description == ""

    def test_collect_skips_unreadable_files(self, tmp_path: Path) -> None:
        skill_dir = _make_skill(tmp_path, "pdf", body=b"data")
        locked = skill_dir / "locked.txt"
        locked.write_bytes(b"secret")
        locked.chmod(0o000)
        try:
            result = GitInstaller()._collect_skill_files(skill_dir)
        finally:
            locked.chmod(0o644)
        assert set(result.files) == {"SKILL.md", "data.txt"}


class TestSkillMdMetadata:
    @pytest.mark.parametrize(
        ("content", "expected"),
        [
            (SKILL_MD, ("Alpha", "does alpha")),
            (b"no frontmatter", ("unnamed_skill", "")),
            (b"---\nbroken: [\n---\nbody", ("unnamed_skill", "")),
            (b"---\n- a\n- b\n---\nbody", ("unnamed_skill", "")),
        ],
    )
    def test_parse_skill_md_metadata(self, content: bytes, expected: tuple[str, str]) -> None:
        assert parse_skill_md_metadata(content) == expected


class TestGitInstallerDownload:
    @pytest.mark.asyncio
    async def test_download_cleans_temp_dir(self, tmp_path: Path) -> None:
        installer = GitInstaller()
        seen: dict[str, Path] = {}

        async def _fake_clone(_self: object, url: str, target: Path, *, ref: str | None = None) -> None:
            seen["target"] = target
            _make_skill(target, "skills/pdf", body=b"data")

        with (
            patch.object(GitInstaller, "_git_clone", new=_fake_clone),
            patch("myrm_agent_harness.agent.skills.market.installers.git_installer.shutil.rmtree") as rmtree,
        ):
            result = await installer.download("https://example.invalid/x.git", "skills/pdf")

        assert rmtree.called
        assert result.files["data.txt"] == b"data"

    @pytest.mark.asyncio
    async def test_clone_failure_propagates_and_cleans(self) -> None:
        installer = GitInstaller()
        with (
            patch.object(
                GitInstaller,
                "_git_clone",
                new=AsyncMock(side_effect=ValueError("Git clone failed: nope")),
            ),
            patch("myrm_agent_harness.agent.skills.market.installers.git_installer.shutil.rmtree") as rmtree,
            pytest.raises(ValueError, match="Git clone failed"),
        ):
            await installer.download("https://example.invalid/x.git")

        assert rmtree.called

    @pytest.mark.asyncio
    async def test_clone_timeout_reports_url(self, tmp_path: Path) -> None:
        proc = MagicMock()
        proc.communicate = AsyncMock(side_effect=TimeoutError)
        proc.returncode = None

        with (
            patch(
                "myrm_agent_harness.agent.skills.market.installers.git_installer.asyncio.create_subprocess_exec",
                new=AsyncMock(return_value=proc),
            ),
            pytest.raises(ValueError, match="timed out after 60s"),
        ):
            await GitInstaller()._git_clone("https://example.invalid/x.git", tmp_path)

        assert proc.kill.called

    @pytest.mark.asyncio
    async def test_clone_reports_stderr(self, tmp_path: Path) -> None:
        proc = MagicMock()
        proc.communicate = AsyncMock(return_value=(b"", b"permission denied"))
        proc.returncode = 128

        with (
            patch(
                "myrm_agent_harness.agent.skills.market.installers.git_installer.asyncio.create_subprocess_exec",
                new=AsyncMock(return_value=proc),
            ),
            pytest.raises(ValueError, match="permission denied"),
        ):
            await GitInstaller()._git_clone("https://example.invalid/x.git", tmp_path)

    @pytest.mark.asyncio
    @pytest.mark.parametrize("ref", [None, "0123456789abcdef0123456789abcdef01234567"], ids=["clone", "pinned-commit"])
    async def test_download_without_a_git_executable_is_a_readable_failure(self, ref: str | None) -> None:
        with (
            patch(_SPAWN, new=AsyncMock(side_effect=FileNotFoundError(2, "No such file or directory"))),
            pytest.raises(
                GitUnavailableError, match=r"Git (clone|init) failed: the git executable could not be started"
            ),
        ):
            await GitInstaller().download("https://example.invalid/x.git", ref=ref)

    @pytest.mark.asyncio
    async def test_clone_includes_branch_flag(self, tmp_path: Path) -> None:
        argv = await _clone_argv(tmp_path, ref="dev")

        assert argv[argv.index("--branch") + 1] == "dev"

    @pytest.mark.asyncio
    async def test_clone_separates_url_from_options(self, tmp_path: Path) -> None:
        argv = await _clone_argv(tmp_path, ref="dev")

        assert argv[-3:] == ("--", "https://example.invalid/x.git", str(tmp_path))

    @pytest.mark.asyncio
    async def test_clone_rejects_a_url_git_would_read_as_an_option(self, tmp_path: Path) -> None:
        with (
            patch(
                "myrm_agent_harness.agent.skills.market.installers.git_installer.asyncio.create_subprocess_exec",
                new=AsyncMock(),
            ) as spawn,
            pytest.raises(ValueError, match="must not start with '-'"),
        ):
            await GitInstaller()._git_clone("--upload-pack=touch /tmp/pwned", tmp_path)

        spawn.assert_not_called()
