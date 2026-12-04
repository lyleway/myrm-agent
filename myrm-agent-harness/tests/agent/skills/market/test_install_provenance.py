"""A market install from git leaves a provenance record that can fetch the same files again (real ``git``, real install pipeline).

[INPUT]
- myrm_agent_harness.agent.skills.market.service: `BaseSkillMarketService.install` (download, quarantine, scan, promotion)
- myrm_agent_harness.agent.skills.market.helpers: `read_origin`
- tests.support.git_probe: real ``git`` helpers

[OUTPUT]
- pytest suite: ``origin.json`` carries the repository, the resolved commit, the requested ref, the skill directory and
  the paths left out; an install pinned to a commit installs that commit; a request no skill answers to installs nothing

[POS]
End-to-end check of the provenance chain: installer revision → market service → origin file.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from myrm_agent_harness.agent.skills.market.helpers import read_origin
from myrm_agent_harness.agent.skills.market.service import BaseSkillMarketService
from myrm_agent_harness.backends.skills.market_protocols import SkillInstallResult, SkillSearchResult
from tests.support.git_probe import git, repository

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="needs git")


@pytest.fixture(autouse=True)
def _isolated_user_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    global_config = tmp_path / "global.gitconfig"
    global_config.write_text("")
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(global_config))


def _skill_md(version: str) -> str:
    return f"---\nname: alpha\ndescription: alpha v{version}\nversion: {version}.0.0\n---\n# Alpha {version}\n"


def _commit_version(repo: Path, version: str) -> str:
    skill = repo / "skills" / "alpha" / "SKILL.md"
    skill.parent.mkdir(parents=True, exist_ok=True)
    skill.write_text(_skill_md(version))
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", f"v{version}")
    done = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], check=True, capture_output=True, text=True)
    return done.stdout.strip()


def _detail(
    repo: Path, *, subdirectory: str | None, ref: str | None = None, exclude: tuple[str, ...] = ()
) -> SkillSearchResult:
    return SkillSearchResult(
        id="acme/tools/skills/alpha",
        name="alpha",
        description="d",
        source="github",
        author="acme",
        install_url=f"file://{repo}",
        install_method="git",
        subdirectory=subdirectory,
        ref=ref,
        exclude=exclude,
    )


async def _install(detail: SkillSearchResult, install_root: Path) -> SkillInstallResult:
    with (
        patch.object(BaseSkillMarketService, "get_detail", return_value=detail),
        patch("myrm_agent_harness.agent.skills.market.service.LOCAL_INSTALL_DIR", install_root),
    ):
        return await BaseSkillMarketService().install(detail.id, "github")


async def test_the_origin_file_records_the_commit_and_the_directory_that_were_installed(tmp_path: Path) -> None:
    repo = repository(tmp_path / "repo", keep="README.md")
    head = _commit_version(repo, "1")
    root = tmp_path / "installed"

    result = await _install(_detail(repo, subdirectory="alpha"), root)

    assert result.success, result.error
    origin = read_origin(root / "alpha")
    assert origin["source"] == "github"
    assert origin["skill_id"] == "acme/tools/skills/alpha"
    assert origin["repository"] == f"file://{repo}"
    assert origin["commit_sha"] == head
    assert origin["subdirectory"] == "skills/alpha"
    assert "ref" not in origin
    assert "excluded" not in origin


async def test_the_origin_file_records_what_was_left_out_of_the_install(tmp_path: Path) -> None:
    repo = repository(tmp_path / "repo", keep="README.md")
    _commit_version(repo, "1")
    tests = repo / "skills" / "alpha" / "tests"
    tests.mkdir()
    (tests / "test_alpha.py").write_text("def test(): ...")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "tests")
    root = tmp_path / "installed"

    result = await _install(_detail(repo, subdirectory="skills/alpha", exclude=("tests",)), root)

    assert result.success, result.error
    assert not (root / "alpha" / "tests").exists()
    assert read_origin(root / "alpha")["excluded"] == ["tests"]


async def test_an_install_pinned_to_a_commit_installs_that_commit(tmp_path: Path) -> None:
    repo = repository(tmp_path / "repo", keep="README.md")
    pinned = _commit_version(repo, "1")
    _commit_version(repo, "2")
    root = tmp_path / "installed"

    result = await _install(_detail(repo, subdirectory="skills/alpha", ref=pinned), root)

    assert result.success, result.error
    assert "alpha v1" in (root / "alpha" / "SKILL.md").read_text()
    origin = read_origin(root / "alpha")
    assert (origin["commit_sha"], origin["ref"]) == (pinned, pinned)


async def test_a_request_no_skill_answers_to_installs_nothing_and_names_the_alternatives(tmp_path: Path) -> None:
    repo = repository(tmp_path / "repo", keep="README.md")
    _commit_version(repo, "1")
    root = tmp_path / "installed"

    result = await _install(_detail(repo, subdirectory="minimalist-ui"), root)

    assert result.success is False
    assert "No skill named 'minimalist-ui'" in (result.error or "")
    assert "alpha (skills/alpha)" in (result.error or "")
    assert not root.exists() or not any(root.iterdir())
