"""Every recommended skill installs through the real market pipeline at its pinned commit.

Network test: it fetches each entry's repository, so it only runs with the ``e2e`` marker. Every entry is fetched both
ways a pinned commit can arrive: through git, and, with no git on PATH, as GitHub's commit archive, which is how an image
without git (the official server image) installs it. Move a pin in ``assets/recommended_skills.yaml`` only after this
passes against the new commit: it is the evidence that the reviewed files still fit the install size limits, scan clean
and carry the license the manifest states. The ``recommended-skills-pins.yml`` workflow runs it weekly and on every push
that changes what it reads, so a pin that has gone stale (repository deleted, commit unreachable, a scan that now flags
the skill) turns that workflow red.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest
from myrm_agent_harness.agent.skills.market.sanitizer import SKILL_MD_FILE
from myrm_agent_harness.agent.skills.market.service import BaseSkillMarketService

from app.core.skills.marketplace.recommended import (
    RECOMMENDED_SOURCE,
    RecommendedSkill,
    RecommendedSkillSource,
    load_recommended_skills,
)

pytestmark = [pytest.mark.e2e, pytest.mark.integration]

# The line a license text opens with, per SPDX identifier. An entry whose license is missing here cannot be checked, so
# the test fails and asks for the title instead of letting the claim through.
_LICENSE_TITLES = {"MIT": "MIT License", "Apache-2.0": "Apache License"}

_ENTRIES = load_recommended_skills()


def _is_left_out(path: str, entry: RecommendedSkill) -> bool:
    """Whether the entry's ``exclude`` takes this path: the entry itself or anything below it."""
    return any(path == left_out or path.startswith(f"{left_out}/") for left_out in entry.exclude)


@pytest.fixture
def market() -> BaseSkillMarketService:
    service = BaseSkillMarketService()
    service.register_source(RecommendedSkillSource())
    return service


@pytest.fixture(params=["git", "archive"])
def transport(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """How the pinned commit reaches the installer; ``archive`` takes git off PATH, so the install has to use the archive."""
    if request.param == "archive":
        monkeypatch.setenv("PATH", str(tmp_path / "no-git"))
        assert shutil.which("git") is None


@pytest.mark.usefixtures("transport")
@pytest.mark.parametrize("entry", _ENTRIES, ids=lambda entry: entry.name)
async def test_preview_fetches_the_reviewed_files_and_they_scan_clean(
    market: BaseSkillMarketService, entry: RecommendedSkill
) -> None:
    preview = await market.preview(entry.name, RECOMMENDED_SOURCE)

    assert preview.name == entry.name
    assert preview.is_clean, preview.scan_findings
    assert SKILL_MD_FILE in preview.files
    assert [path for path in preview.files if _is_left_out(path, entry)] == []


@pytest.mark.usefixtures("transport")
@pytest.mark.parametrize("entry", _ENTRIES, ids=lambda entry: entry.name)
async def test_install_succeeds_and_records_the_pinned_revision(
    market: BaseSkillMarketService, entry: RecommendedSkill, tmp_path: Path
) -> None:
    with patch("myrm_agent_harness.agent.skills.market.service.LOCAL_INSTALL_DIR", tmp_path):
        result = await market.install(entry.name, RECOMMENDED_SOURCE)

    assert result.success, result.error
    installed = tmp_path / entry.name
    origin = json.loads((installed / "origin.json").read_text(encoding="utf-8"))
    assert origin["source"] == RECOMMENDED_SOURCE
    assert origin["repository"] == entry.repository
    assert origin["subdirectory"] == entry.path
    assert origin["commit_sha"] == entry.commit
    assert origin.get("excluded", []) == list(entry.exclude)
    assert not any(_is_left_out(path.relative_to(installed).as_posix(), entry) for path in installed.rglob("*"))


@pytest.mark.parametrize("entry", _ENTRIES, ids=lambda entry: entry.name)
async def test_declared_license_is_the_one_the_repository_states_at_the_pinned_commit(entry: RecommendedSkill) -> None:
    title = _LICENSE_TITLES.get(entry.license)
    assert title, f"Add the opening line of the {entry.license} license text to _LICENSE_TITLES"

    owner_and_repo = entry.repository.removeprefix("https://github.com/")
    async with httpx.AsyncClient(timeout=30.0, follow_redirects=True) as client:
        response = await client.get(f"https://raw.githubusercontent.com/{owner_and_repo}/{entry.commit}/LICENSE")

    assert response.status_code == 200
    assert title in response.text[:200]
