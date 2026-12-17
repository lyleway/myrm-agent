"""Unit tests for the pinned install path of the skill market service: a result that names a commit downloads exactly that commit, and the revision the installer reports reaches the install record.

[INPUT]
- myrm_agent_harness.agent.skills.market.service::BaseSkillMarketService
- myrm_agent_harness.agent.skills.market.installers.base::SourceRevision
- tests.support.market_install_stubs

[OUTPUT]
- pytest suite covering the ref and the paths left out that reach the download of an install and a preview, and the
  repository, commit, ref and folder an install from a link records

[POS]
myrm-agent-harness/tests/agent/skills/market/test_service_install_pinned.py
"""

from __future__ import annotations

from unittest.mock import patch

import pytest

from myrm_agent_harness.agent.skills.market.installers.base import SourceRevision
from myrm_agent_harness.agent.skills.market.service import BaseSkillMarketService
from myrm_agent_harness.backends.skills.market_protocols import SkillSearchResult
from tests.support.market_install_stubs import async_return, downloaded, last_await

_PINNED = "0123456789abcdef0123456789abcdef01234567"


@pytest.mark.asyncio
async def test_install_downloads_at_the_pinned_ref_and_keeps_the_revision(service: BaseSkillMarketService) -> None:
    detail = SkillSearchResult(
        id="repo:alpha",
        name="Alpha",
        description="d",
        source="repo",
        author="a",
        install_url="https://example.invalid/o/r.git",
        install_method="git",
        subdirectory="skills/alpha",
        ref=_PINNED,
        exclude=("tests",),
    )
    revision = SourceRevision("https://example.invalid/o/r.git", _PINNED, _PINNED, "skills/alpha", ("tests",))
    download = async_return(downloaded(revision))

    with (
        patch.object(BaseSkillMarketService, "get_detail", return_value=detail),
        patch.object(type(service._git_installer), "download", new=download),
        patch.object(BaseSkillMarketService, "install_files", new=async_return("quarantined")) as quarantine,
    ):
        await service.install("repo:alpha", "repo")

    download.assert_awaited_once_with(
        "https://example.invalid/o/r.git", "skills/alpha", ref=_PINNED, exclude=("tests",)
    )
    _, kwargs = last_await(quarantine)
    assert kwargs["revision"] == revision


@pytest.mark.asyncio
async def test_preview_downloads_at_the_pinned_ref(service: BaseSkillMarketService) -> None:
    detail = SkillSearchResult(
        id="repo:alpha",
        name="Alpha",
        description="d",
        source="repo",
        author="a",
        install_url="https://example.invalid/o/r.git",
        install_method="git",
        ref=_PINNED,
    )
    download = async_return(downloaded())

    with (
        patch.object(BaseSkillMarketService, "get_detail", return_value=detail),
        patch.object(type(service._git_installer), "download", new=download),
    ):
        await service.preview("repo:alpha", "repo")

    download.assert_awaited_once_with("https://example.invalid/o/r.git", None, ref=_PINNED, exclude=())


@pytest.mark.asyncio
async def test_install_from_url_records_the_skill_the_link_resolved_to(service: BaseSkillMarketService) -> None:
    revision = SourceRevision("https://github.com/o/r.git", _PINNED, "main", "skills/alpha")
    download = async_return(downloaded(revision))

    with (
        patch.object(type(service._git_installer), "download", new=download),
        patch.object(BaseSkillMarketService, "install_files", new=async_return("quarantined")) as quarantine,
    ):
        await service.install_from_url("https://github.com/o/r/tree/main/skills")

    download.assert_awaited_once_with("https://github.com/o/r.git", subdirectory="skills", ref="main")
    args, kwargs = last_await(quarantine)
    assert args[0] == "o/r/skills/alpha"
    assert kwargs["source"] == "github"
    assert kwargs["revision"] == revision


@pytest.mark.asyncio
async def test_install_from_url_of_a_whole_repository_records_the_repository(service: BaseSkillMarketService) -> None:
    revision = SourceRevision("https://github.com/o/r.git", _PINNED, None, "")

    with (
        patch.object(type(service._git_installer), "download", new=async_return(downloaded(revision))),
        patch.object(BaseSkillMarketService, "install_files", new=async_return("quarantined")) as quarantine,
    ):
        await service.install_from_url("o/r")

    args, _ = last_await(quarantine)
    assert args[0] == "o/r"
