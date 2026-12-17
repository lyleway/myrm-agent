"""Unit tests for BaseSkillMarketService (framework-layer skill discovery): preview, URL installs and uninstall."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from myrm_agent_harness.agent.skills.market.installers.base import InstalledSkillFiles
from myrm_agent_harness.agent.skills.market.preview import SkillPreviewResult
from myrm_agent_harness.agent.skills.market.service import BaseSkillMarketService
from myrm_agent_harness.agent.skills.market.sources.github import GitHubRef


class TestPreview:
    @pytest.mark.asyncio
    async def test_preview_not_found_raises(self, monkeypatch: pytest.MonkeyPatch) -> None:
        svc = BaseSkillMarketService()

        async def no_detail(sid: str, src: str) -> None:
            return None

        monkeypatch.setattr(svc, "get_detail", no_detail)
        with pytest.raises(ValueError, match="Skill not found"):
            await svc.preview("missing", "github")

    @pytest.mark.asyncio
    async def test_preview_prebuilt_returns_minimal(self, monkeypatch: pytest.MonkeyPatch) -> None:
        svc = BaseSkillMarketService()
        detail = MagicMock()
        detail.install_method = "direct"
        detail.source = "prebuilt"
        detail.id = "prebuilt-1"
        detail.name = "Prebuilt Skill"
        detail.description = "desc"
        detail.version = "1.0"

        async def mock_detail(sid: str, src: str) -> MagicMock:
            return detail

        monkeypatch.setattr(svc, "get_detail", mock_detail)
        result = await svc.preview("prebuilt-1", "prebuilt")
        assert isinstance(result, SkillPreviewResult)
        assert result.files == ["SKILL.md"]

    @pytest.mark.asyncio
    async def test_preview_git_with_scan(self, monkeypatch: pytest.MonkeyPatch) -> None:
        svc = BaseSkillMarketService()
        detail = MagicMock()
        detail.install_method = "git"
        detail.source = "github"
        detail.id = "git-1"
        detail.name = "Git Skill"
        detail.install_url = "https://github.com/test/repo"
        detail.subdirectory = None
        detail.version = "2.0"

        async def mock_detail(sid: str, src: str) -> MagicMock:
            return detail

        monkeypatch.setattr(svc, "get_detail", mock_detail)

        skill_files = MagicMock()
        skill_files.name = "Git Skill"
        skill_files.description = "A git skill"
        skill_files.files = {"main.py": b"print('hello')"}

        monkeypatch.setattr(svc._git_installer, "download", AsyncMock(return_value=skill_files))

        result = await svc.preview("git-1", "github")
        assert isinstance(result, SkillPreviewResult)
        assert "main.py" in result.files

    @pytest.mark.asyncio
    async def test_preview_zip(self, monkeypatch: pytest.MonkeyPatch) -> None:
        svc = BaseSkillMarketService()
        detail = MagicMock()
        detail.install_method = "zip"
        detail.source = "skills_sh"
        detail.id = "zip-1"
        detail.name = "Zip Skill"
        detail.install_url = "https://example.com/skill.zip"
        detail.subdirectory = None
        detail.version = "1.0"

        async def mock_detail(sid: str, src: str) -> MagicMock:
            return detail

        monkeypatch.setattr(svc, "get_detail", mock_detail)

        skill_files = MagicMock()
        skill_files.name = "Zip Skill"
        skill_files.description = "zip skill"
        skill_files.files = {"skill.yaml": b"name: zip"}

        monkeypatch.setattr(svc._zip_installer, "download", AsyncMock(return_value=skill_files))

        result = await svc.preview("zip-1", "skills_sh")
        assert isinstance(result, SkillPreviewResult)

    @pytest.mark.asyncio
    async def test_preview_unsupported_method_raises(self, monkeypatch: pytest.MonkeyPatch) -> None:
        svc = BaseSkillMarketService()
        detail = MagicMock()
        detail.install_method = "ftp"
        detail.source = "github"

        async def mock_detail(sid: str, src: str) -> MagicMock:
            return detail

        monkeypatch.setattr(svc, "get_detail", mock_detail)
        with pytest.raises(ValueError, match="Unsupported"):
            await svc.preview("x", "github")


class TestInstallFromUrl:
    @pytest.mark.asyncio
    async def test_install_from_url_success(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        svc = BaseSkillMarketService()
        ref = GitHubRef(owner="test", repo="skill-repo")

        skill_files = InstalledSkillFiles(name="url-skill", description="", files={"main.py": b"print('hi')"})

        with patch(
            "myrm_agent_harness.agent.skills.market.sources.github.parse_github_url",
            return_value=ref,
        ):
            monkeypatch.setattr(svc._git_installer, "download", AsyncMock(return_value=skill_files))
            with patch(
                "myrm_agent_harness.agent.skills.market.service.LOCAL_INSTALL_DIR",
                tmp_path,
            ):
                result = await svc.install_from_url("https://github.com/test/skill-repo")
                assert result.success is True

    @pytest.mark.asyncio
    async def test_install_from_url_bad_url(self) -> None:
        svc = BaseSkillMarketService()

        with patch(
            "myrm_agent_harness.agent.skills.market.sources.github.parse_github_url",
            side_effect=ValueError("Invalid URL"),
        ):
            result = await svc.install_from_url("not-a-url")
            assert result.success is False
            assert "Invalid URL" in (result.error or "")

    @pytest.mark.asyncio
    async def test_install_from_url_download_error(self, monkeypatch: pytest.MonkeyPatch) -> None:
        svc = BaseSkillMarketService()
        ref = GitHubRef(owner="test", repo="repo")

        with patch(
            "myrm_agent_harness.agent.skills.market.sources.github.parse_github_url",
            return_value=ref,
        ):
            monkeypatch.setattr(svc._git_installer, "download", AsyncMock(side_effect=ValueError("Clone failed")))
            result = await svc.install_from_url("https://github.com/test/repo")
            assert result.success is False
            assert "Clone failed" in (result.error or "")

    @pytest.mark.asyncio
    async def test_install_from_url_with_progress(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        svc = BaseSkillMarketService()
        ref = GitHubRef(owner="test", repo="repo")
        progress_log: list[str] = []

        def on_progress(sid: str, stage: str, msg: str) -> None:
            progress_log.append(stage)

        skill_files = InstalledSkillFiles(name="url-skill", description="", files={"main.py": b"code"})

        with patch(
            "myrm_agent_harness.agent.skills.market.sources.github.parse_github_url",
            return_value=ref,
        ):
            monkeypatch.setattr(svc._git_installer, "download", AsyncMock(return_value=skill_files))
            with patch(
                "myrm_agent_harness.agent.skills.market.service.LOCAL_INSTALL_DIR",
                tmp_path,
            ):
                await svc.install_from_url("https://github.com/test/repo", progress_callback=on_progress)

        assert "resolving" in progress_log
        assert "downloading" in progress_log


class TestUninstall:
    @pytest.mark.asyncio
    async def test_uninstall_non_local_rejected(self) -> None:
        svc = BaseSkillMarketService()
        result = await svc.uninstall("github::some-skill")
        assert result.success is False
        assert "local" in (result.error or "").lower()

    @pytest.mark.asyncio
    async def test_uninstall_path_traversal_rejected(self) -> None:
        svc = BaseSkillMarketService()
        result = await svc.uninstall("local::../../etc")
        assert result.success is False
        assert result.error

    @pytest.mark.asyncio
    async def test_uninstall_nonexistent_skill(self) -> None:
        svc = BaseSkillMarketService()
        result = await svc.uninstall("local::nonexistent_skill_xyz")
        assert result.success is False
        assert "not found" in (result.error or "").lower()


class TestUninstallSuccess:
    @pytest.mark.asyncio
    async def test_uninstall_success(self, tmp_path: Path) -> None:
        from myrm_agent_harness.backends.skills.local_skill_id import (
            local_skill_id_from_path,
        )

        svc = BaseSkillMarketService()
        skill_dir = tmp_path / "my-skill"
        skill_dir.mkdir()
        (skill_dir / "main.py").write_text("code")

        canonical_id = local_skill_id_from_path(skill_dir)

        with patch("myrm_agent_harness.agent.skills.market.service.LOCAL_INSTALL_DIR", tmp_path):
            result = await svc.uninstall(canonical_id)

        assert result.success is True
        assert not skill_dir.exists()

    @pytest.mark.asyncio
    async def test_uninstall_empty_name(self) -> None:
        svc = BaseSkillMarketService()
        result = await svc.uninstall("local::")
        assert result.success is False

    @pytest.mark.asyncio
    async def test_uninstall_rmtree_failure_returns_error(self, tmp_path: Path) -> None:
        from myrm_agent_harness.backends.skills.local_skill_id import (
            local_skill_id_from_path,
        )

        svc = BaseSkillMarketService()
        skill_dir = tmp_path / "my-skill"
        skill_dir.mkdir()
        (skill_dir / "main.py").write_text("code")
        canonical_id = local_skill_id_from_path(skill_dir)

        with (
            patch("myrm_agent_harness.agent.skills.market.service.LOCAL_INSTALL_DIR", tmp_path),
            patch(
                "myrm_agent_harness.agent.skills.market.file_uninstall.shutil.rmtree",
                side_effect=OSError("permission denied"),
            ),
        ):
            result = await svc.uninstall(canonical_id)

        assert result.success is False
        assert "Failed to remove skill directory" in (result.error or "")
