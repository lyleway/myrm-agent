"""Which skill of a git repository an install picks, and which commit it came from (real ``git``, local repos).

[INPUT]
- myrm_agent_harness.agent.skills.market.installers.git_installer: `GitInstaller.download` (a real shallow clone or commit fetch)
- myrm_agent_harness.core.security.safe_git: `GitHardeningError` (the refusal the pinned checkout turns into an install error)
- tests.support.git_probe: real ``git`` helpers

[OUTPUT]
- The install reports the commit, the ref and the skill directory it used; a full commit SHA pins the download to that
  commit and checks it out without running a hook the user's git configuration names, or fails when git will not
  harden that checkout; paths named in ``exclude`` are left out before the size limits apply; a skill in a
  dot-directory of an agent host installs by name; a name that matches no skill is an error that lists what the
  repository holds, never the skill next to it

[POS]
Behaviour tests for source provenance and skill selection, on committed repositories cloned the way the market clones them.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from myrm_agent_harness.agent.skills.market.installers import git_installer
from myrm_agent_harness.agent.skills.market.installers.git_installer import GitInstaller
from myrm_agent_harness.agent.skills.market.installers.skill_locator import SkillSelectionError
from myrm_agent_harness.core.security.safe_git import GitHardeningError
from tests.support.git_probe import clear, fired, git, repository

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="needs git")


def _skill_md(name: str, version: str = "1") -> bytes:
    return f"---\nname: {name}\ndescription: {name} v{version}\n---\n# {name} {version}\n".encode()


@pytest.fixture(autouse=True)
def _isolated_user_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    global_config = tmp_path / "global.gitconfig"
    global_config.write_text("")
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(global_config))


def _add(repo: Path, relative: str, content: bytes) -> None:
    path = repo / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)


def _commit(repo: Path, message: str = "change") -> str:
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "--allow-empty", "-m", message)
    return _head(repo)


def _head(repo: Path) -> str:
    done = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], check=True, capture_output=True, text=True)
    return done.stdout.strip()


def _url(repo: Path) -> str:
    return f"file://{repo}"


def _repo(tmp_path: Path) -> Path:
    return repository(tmp_path / "repo", keep="README.md")


class TestRevision:
    async def test_reports_the_commit_the_files_came_from(self, tmp_path: Path) -> None:
        repo = _repo(tmp_path)
        _add(repo, "skills/alpha/SKILL.md", _skill_md("alpha"))
        head = _commit(repo)

        result = await GitInstaller().download(_url(repo), "skills/alpha")

        assert result.revision is not None
        assert (result.revision.repository, result.revision.commit) == (_url(repo), head)
        assert (result.revision.ref, result.revision.subdirectory) == (None, "skills/alpha")

    async def test_reports_the_directory_a_name_resolved_to(self, tmp_path: Path) -> None:
        repo = _repo(tmp_path)
        _add(repo, "plugins/design/skills/alpha/SKILL.md", _skill_md("alpha"))
        _commit(repo)

        result = await GitInstaller().download(_url(repo), "alpha")

        assert result.revision is not None
        assert result.revision.subdirectory == "plugins/design/skills/alpha"

    async def test_a_skill_at_the_repository_root_has_an_empty_subdirectory(self, tmp_path: Path) -> None:
        repo = _repo(tmp_path)
        _add(repo, "SKILL.md", _skill_md("root"))
        _commit(repo)

        result = await GitInstaller().download(_url(repo))

        assert result.name == "root"
        assert result.revision is not None
        assert result.revision.subdirectory == ""

    async def test_a_branch_is_cloned_and_recorded(self, tmp_path: Path) -> None:
        repo = _repo(tmp_path)
        _add(repo, "skills/alpha/SKILL.md", _skill_md("alpha", "main"))
        _commit(repo)
        git(repo, "checkout", "-q", "-b", "feature")
        _add(repo, "skills/alpha/SKILL.md", _skill_md("alpha", "feature"))
        feature_head = _commit(repo)
        git(repo, "checkout", "-q", "-")

        result = await GitInstaller().download(_url(repo), "skills/alpha", ref="feature")

        assert result.description == "alpha vfeature"
        assert result.revision is not None
        assert (result.revision.ref, result.revision.commit) == ("feature", feature_head)


class TestPinnedCommit:
    async def test_a_full_sha_installs_that_commit_not_the_branch_tip(self, tmp_path: Path) -> None:
        repo = _repo(tmp_path)
        _add(repo, "skills/alpha/SKILL.md", _skill_md("alpha", "1"))
        pinned = _commit(repo, "v1")
        _add(repo, "skills/alpha/SKILL.md", _skill_md("alpha", "2"))
        _commit(repo, "v2")

        result = await GitInstaller().download(_url(repo), "skills/alpha", ref=pinned)

        assert result.description == "alpha v1"
        assert result.revision is not None
        assert (result.revision.commit, result.revision.ref) == (pinned, pinned)

    async def test_an_upper_case_sha_is_recorded_in_lower_case(self, tmp_path: Path) -> None:
        repo = _repo(tmp_path)
        _add(repo, "skills/alpha/SKILL.md", _skill_md("alpha"))
        pinned = _commit(repo)

        result = await GitInstaller().download(_url(repo), "skills/alpha", ref=pinned.upper())

        assert result.revision is not None
        assert result.revision.commit == pinned

    async def test_a_commit_the_repository_does_not_have_fails_the_install(self, tmp_path: Path) -> None:
        repo = _repo(tmp_path)
        _add(repo, "skills/alpha/SKILL.md", _skill_md("alpha"))
        _commit(repo)

        with pytest.raises(ValueError, match="Git fetch failed"):
            await GitInstaller().download(_url(repo), "skills/alpha", ref="f" * 40)

    async def test_a_short_sha_is_read_as_a_branch_name(self, tmp_path: Path) -> None:
        repo = _repo(tmp_path)
        _add(repo, "skills/alpha/SKILL.md", _skill_md("alpha"))
        short = _commit(repo)[:12]

        with pytest.raises(ValueError, match="Git clone failed"):
            await GitInstaller().download(_url(repo), "skills/alpha", ref=short)

    @pytest.mark.skipif(sys.platform == "win32", reason="the hook is a POSIX shell script")
    async def test_the_checkout_runs_no_hook_the_users_git_configuration_names(self, tmp_path: Path) -> None:
        repo = _repo(tmp_path)
        _add(repo, "skills/alpha/SKILL.md", _skill_md("alpha"))
        pinned = _commit(repo)
        markers = tmp_path / "markers"
        markers.mkdir()
        hooks = tmp_path / "hooks"
        hooks.mkdir()
        hook = hooks / "post-checkout"
        hook.write_text(f"#!/bin/sh\ntouch '{markers}/post-checkout'\n")
        hook.chmod(0o755)
        Path(os.environ["GIT_CONFIG_GLOBAL"]).write_text(f"[core]\n\thooksPath = {hooks}\n")

        # Control: the same configuration does run the hook for an ordinary checkout, so a silent install is the
        # hardening at work and not a hook that never fires.
        control = tmp_path / "control"
        control.mkdir()
        git(control, "init", "-q")
        git(control, "fetch", "-q", "--depth", "1", _url(repo), pinned)
        git(control, "checkout", "-q", "--detach", "FETCH_HEAD")
        assert fired(markers) == {"post-checkout"}
        clear(markers)

        result = await GitInstaller().download(_url(repo), "skills/alpha", ref=pinned)

        assert result.description == "alpha v1"
        assert fired(markers) == set()

    async def test_a_checkout_git_will_not_harden_fails_the_install(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        repo = _repo(tmp_path)
        _add(repo, "skills/alpha/SKILL.md", _skill_md("alpha"))
        pinned = _commit(repo)

        async def refuse(*_args: object, **_kwargs: object) -> list[str]:
            raise GitHardeningError("the repository is not the directory's own")

        monkeypatch.setattr(git_installer, "hardened_git_argv_async", refuse)

        with pytest.raises(ValueError, match="Git checkout refused: the repository is not the directory's own"):
            await GitInstaller().download(_url(repo), "skills/alpha", ref=pinned)

    async def test_the_download_directory_is_removed_after_success_and_after_failure(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        repo = _repo(tmp_path)
        _add(repo, "skills/alpha/SKILL.md", _skill_md("alpha"))
        pinned = _commit(repo)
        created: list[Path] = []
        make_directory = tempfile.mkdtemp

        def spy(*args: str, **kwargs: str) -> str:
            created.append(Path(make_directory(*args, **kwargs)))
            return str(created[-1])

        monkeypatch.setattr(tempfile, "mkdtemp", spy)

        await GitInstaller().download(_url(repo), "skills/alpha", ref=pinned)
        with pytest.raises(ValueError, match="Git fetch failed"):
            await GitInstaller().download(_url(repo), "skills/alpha", ref="e" * 40)

        assert len(created) == 2
        assert not any(path.exists() for path in created)


class TestExclude:
    @staticmethod
    def _skill_repo(tmp_path: Path) -> Path:
        repo = _repo(tmp_path)
        _add(repo, "skills/alpha/SKILL.md", _skill_md("alpha"))
        _add(repo, "skills/alpha/run.py", b"print('x')")
        _add(repo, "skills/alpha/tests/test_run.py", b"def test(): ...")
        _add(repo, "skills/alpha/tests/fixtures/data.json", b"{}")
        _add(repo, "skills/alpha/testing.py", b"HELPERS = 1")
        _add(repo, "skills/alpha/data/big.txt", b"x")
        _commit(repo)
        return repo

    async def test_excluded_directories_and_files_are_left_out_and_recorded(self, tmp_path: Path) -> None:
        repo = self._skill_repo(tmp_path)

        result = await GitInstaller().download(_url(repo), "skills/alpha", exclude=("tests", "data/big.txt"))

        assert result.files.keys() == {"SKILL.md", "run.py", "testing.py"}
        assert result.revision is not None
        assert result.revision.excluded == ("tests", "data/big.txt")

    async def test_an_entry_matches_whole_path_segments_not_name_prefixes(self, tmp_path: Path) -> None:
        repo = self._skill_repo(tmp_path)

        result = await GitInstaller().download(_url(repo), "skills/alpha", exclude=("test",))

        assert "tests/test_run.py" in result.files
        assert "testing.py" in result.files

    async def test_slashes_around_an_entry_do_not_change_what_it_names(self, tmp_path: Path) -> None:
        repo = self._skill_repo(tmp_path)

        result = await GitInstaller().download(_url(repo), "skills/alpha", exclude=("/tests/",))

        assert not any(path.startswith("tests/") for path in result.files)

    async def test_the_skill_file_is_never_left_out(self, tmp_path: Path) -> None:
        repo = self._skill_repo(tmp_path)

        result = await GitInstaller().download(_url(repo), "skills/alpha", exclude=("SKILL.md",))

        assert result.name == "alpha"
        assert "SKILL.md" in result.files

    async def test_excluded_files_do_not_count_against_the_size_limits(self, tmp_path: Path) -> None:
        repo = self._skill_repo(tmp_path)
        _add(repo, "skills/alpha/tests/fixtures/huge.bin", b"\0" * (1024 * 1024 + 1))
        _commit(repo)

        with pytest.raises(ValueError, match="exceeds size limit"):
            await GitInstaller().download(_url(repo), "skills/alpha")
        result = await GitInstaller().download(_url(repo), "skills/alpha", exclude=("tests",))

        assert "tests/fixtures/huge.bin" not in result.files

    async def test_nothing_is_recorded_when_nothing_is_excluded(self, tmp_path: Path) -> None:
        repo = self._skill_repo(tmp_path)

        result = await GitInstaller().download(_url(repo), "skills/alpha")

        assert result.revision is not None
        assert result.revision.excluded == ()


class TestSelection:
    async def test_a_skill_in_a_host_dot_directory_installs_by_name(self, tmp_path: Path) -> None:
        repo = _repo(tmp_path)
        _add(repo, ".claude/skills/alpha/SKILL.md", _skill_md("alpha"))
        _add(repo, ".claude/skills/alpha/run.py", b"print('x')")
        _commit(repo)

        result = await GitInstaller().download(_url(repo), "alpha")

        assert result.files.keys() == {"SKILL.md", "run.py"}
        assert result.revision is not None
        assert result.revision.subdirectory == ".claude/skills/alpha"

    async def test_the_repository_skills_directory_wins_over_its_host_mirrors(self, tmp_path: Path) -> None:
        repo = _repo(tmp_path)
        _add(repo, "skills/alpha/SKILL.md", _skill_md("alpha", "source"))
        _add(repo, ".claude/skills/alpha/SKILL.md", _skill_md("alpha", "mirror"))
        _add(repo, ".cursor/skills/alpha/SKILL.md", _skill_md("alpha", "mirror"))
        _commit(repo)

        result = await GitInstaller().download(_url(repo), "alpha")

        assert result.description == "alpha vsource"

    async def test_a_repository_with_only_mirrors_of_one_skill_installs_without_a_name(self, tmp_path: Path) -> None:
        repo = _repo(tmp_path)
        _add(repo, "skills/alpha/SKILL.md", _skill_md("alpha"))
        _add(repo, ".claude/skills/alpha/SKILL.md", _skill_md("alpha"))
        _commit(repo)

        result = await GitInstaller().download(_url(repo))

        assert result.name == "alpha"

    async def test_a_name_no_skill_has_is_an_error_not_the_skill_next_to_it(self, tmp_path: Path) -> None:
        repo = _repo(tmp_path)
        _add(repo, "skills/design-taste/SKILL.md", _skill_md("design-taste-frontend"))
        _commit(repo)

        with pytest.raises(
            SkillSelectionError, match=r"No skill named 'minimalist-ui'.*design-taste-frontend \(skills/design-taste\)"
        ):
            await GitInstaller().download(_url(repo), "minimalist-ui")

    async def test_a_repository_of_several_skills_needs_a_name(self, tmp_path: Path) -> None:
        repo = _repo(tmp_path)
        _add(repo, "skills/alpha/SKILL.md", _skill_md("alpha"))
        _add(repo, "skills/beta/SKILL.md", _skill_md("beta"))
        _commit(repo)

        with pytest.raises(SkillSelectionError, match=r"Found 2 skills.*alpha \(skills/alpha\), beta \(skills/beta\)"):
            await GitInstaller().download(_url(repo))

    async def test_a_skill_file_in_lower_case_installs_as_skill_md(self, tmp_path: Path) -> None:
        repo = _repo(tmp_path)
        _add(repo, "skills/alpha/skill.md", _skill_md("alpha"))
        _commit(repo)

        result = await GitInstaller().download(_url(repo), "skills/alpha")

        assert result.name == "alpha"
        assert result.files.keys() == {"SKILL.md"}

    async def test_tooling_directories_are_not_searched(self, tmp_path: Path) -> None:
        repo = _repo(tmp_path)
        _add(repo, ".github/skills/ci/SKILL.md", _skill_md("ci"))
        _add(repo, "node_modules/pkg/SKILL.md", _skill_md("pkg"))
        _commit(repo)

        with pytest.raises(ValueError, match=r"SKILL\.md not found"):
            await GitInstaller().download(_url(repo))
