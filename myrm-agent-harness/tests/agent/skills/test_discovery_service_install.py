"""Unit tests for BaseSkillMarketService (framework-layer skill discovery): installs and the quarantine scan."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from myrm_agent_harness.agent.skills.market.installers.base import InstalledSkillFiles
from myrm_agent_harness.agent.skills.market.service import BaseSkillMarketService
from myrm_agent_harness.backends.skills.market_protocols import SkillInstallResult
from myrm_agent_harness.backends.skills.scanning import SkillTrustRecommendation
from myrm_agent_harness.backends.skills.scanning.archive_security import (
    ArchiveSecurityCode,
    ArchiveSecurityError,
    ArchiveSecurityViolation,
    format_archive_security_user_message,
)


class TestInstall:
    @pytest.mark.asyncio
    async def test_install_not_found(self, monkeypatch: pytest.MonkeyPatch) -> None:
        svc = BaseSkillMarketService()

        async def no_detail(sid: str, src: str) -> None:
            return None

        monkeypatch.setattr(svc, "get_detail", no_detail)
        result = await svc.install("missing", "github")
        assert result.success is False
        assert "not found" in (result.error or "").lower()

    @pytest.mark.asyncio
    async def test_install_prebuilt_returns_success(self, monkeypatch: pytest.MonkeyPatch) -> None:
        svc = BaseSkillMarketService()

        detail = MagicMock()
        detail.install_method = "direct"
        detail.source = "prebuilt"
        detail.name = "builtin-tool"
        detail.id = "builtin"

        async def mock_detail(sid: str, src: str) -> MagicMock:
            return detail

        monkeypatch.setattr(svc, "get_detail", mock_detail)
        result = await svc.install("builtin", "prebuilt")
        assert result.success is True
        assert "already installed" in (result.installed_path or "")

    @pytest.mark.asyncio
    async def test_install_progress_callback(self, monkeypatch: pytest.MonkeyPatch) -> None:
        svc = BaseSkillMarketService()
        progress_calls: list[tuple[str, str, str]] = []

        def on_progress(sid: str, stage: str, msg: str) -> None:
            progress_calls.append((sid, stage, msg))

        async def no_detail(sid: str, src: str) -> None:
            return None

        monkeypatch.setattr(svc, "get_detail", no_detail)
        await svc.install("x", "github", progress_callback=on_progress)
        assert any("failed" in c[1] for c in progress_calls)


class TestQuarantineInstall:
    @pytest.mark.asyncio
    async def test_quarantine_clean_install(self, tmp_path: Path) -> None:
        svc = BaseSkillMarketService()
        progress_log: list[str] = []

        def on_progress(sid: str, stage: str, msg: str) -> None:
            progress_log.append(stage)

        files = {
            "README.md": b"# Test Skill\nA simple test skill.",
            "skill.py": b"def run(): return 'hello'",
        }

        with patch("myrm_agent_harness.agent.skills.market.service.LOCAL_INSTALL_DIR", tmp_path):
            result = await svc.install_files(
                "test-id",
                "clean-skill",
                files,
                source="test",
                progress_callback=on_progress,
            )

        assert result.success is True
        assert (tmp_path / "clean-skill" / "README.md").exists()
        assert "quarantine" in progress_log
        assert "scanning" in progress_log
        assert "completed" in progress_log

    @pytest.mark.asyncio
    async def test_quarantine_blocks_path_escape(self, tmp_path: Path) -> None:
        svc = BaseSkillMarketService()
        files = {
            "SKILL.md": b"# escape",
            "../escape.py": b"import os",
        }
        with patch("myrm_agent_harness.agent.skills.market.service.LOCAL_INSTALL_DIR", tmp_path):
            result = await svc.install_files(
                "escape-id",
                "escape-skill",
                files,
                source="test",
            )
        assert result.success is True
        # The escaped file must not be written into the install dir.
        assert not (tmp_path / "escape-skill" / ".." / "escape.py").exists()

    @pytest.mark.asyncio
    async def test_quarantine_install_replaces_existing(self, tmp_path: Path) -> None:
        svc = BaseSkillMarketService()
        old_dir = tmp_path / "existing-skill"
        old_dir.mkdir()
        (old_dir / "old.txt").write_text("old content")

        files = {"new.txt": b"new content"}

        with patch("myrm_agent_harness.agent.skills.market.service.LOCAL_INSTALL_DIR", tmp_path):
            result = await svc.install_files("id", "existing-skill", files, source="test")

        assert result.success is True
        assert (tmp_path / "existing-skill" / "new.txt").exists()
        assert not (tmp_path / "existing-skill" / "old.txt").exists()


class TestInstallGitFlow:
    @pytest.mark.asyncio
    async def test_install_unsupported_method(self, monkeypatch: pytest.MonkeyPatch) -> None:
        svc = BaseSkillMarketService()
        detail = MagicMock()
        detail.install_method = "unknown"
        detail.source = "github"
        detail.name = "test"

        async def mock_detail(sid: str, src: str) -> MagicMock:
            return detail

        monkeypatch.setattr(svc, "get_detail", mock_detail)
        result = await svc.install("x", "github")
        assert result.success is False
        assert "Unsupported" in (result.error or "")

    @pytest.mark.asyncio
    async def test_install_lobehub_direct(self, monkeypatch: pytest.MonkeyPatch) -> None:
        svc = BaseSkillMarketService()
        detail = MagicMock()
        detail.install_method = "direct"
        detail.source = "lobehub"
        detail.name = "lobe-agent"
        detail.id = "lobe-1"

        async def mock_detail(sid: str, src: str) -> MagicMock:
            return detail

        monkeypatch.setattr(svc, "get_detail", mock_detail)

        with (
            patch(
                "myrm_agent_harness.agent.skills.market.service.fetch_lobehub_as_skill",
                new_callable=AsyncMock,
                return_value={"skill.yaml": b"name: lobe-agent"},
            ),
            patch.object(
                svc,
                "install_files",
                new_callable=AsyncMock,
                return_value=SkillInstallResult(success=True),
            ),
        ):
            result = await svc.install("lobe-1", "lobehub")
            assert result.success is True

    @pytest.mark.asyncio
    async def test_install_lobehub_fetch_error(self, monkeypatch: pytest.MonkeyPatch) -> None:
        svc = BaseSkillMarketService()
        detail = MagicMock()
        detail.install_method = "direct"
        detail.source = "lobehub"
        detail.name = "lobe-agent"

        async def mock_detail(sid: str, src: str) -> MagicMock:
            return detail

        monkeypatch.setattr(svc, "get_detail", mock_detail)

        with patch(
            "myrm_agent_harness.agent.skills.market.service.fetch_lobehub_as_skill",
            new_callable=AsyncMock,
            side_effect=ValueError("Template not found"),
        ):
            result = await svc.install("lobe-1", "lobehub")
            assert result.success is False
            assert "Template not found" in (result.error or "")

    @pytest.mark.asyncio
    async def test_install_git_flow(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        svc = BaseSkillMarketService()
        detail = MagicMock()
        detail.install_method = "git"
        detail.source = "github"
        detail.name = "git-skill"
        detail.install_url = "https://github.com/test/repo"
        detail.subdirectory = None
        detail.version = "1.0"

        async def mock_detail(sid: str, src: str) -> MagicMock:
            return detail

        monkeypatch.setattr(svc, "get_detail", mock_detail)

        skill_files = InstalledSkillFiles(name="git-skill", description="", files={"README.md": b"# Test"})

        monkeypatch.setattr(svc._git_installer, "download", AsyncMock(return_value=skill_files))

        with patch("myrm_agent_harness.agent.skills.market.service.LOCAL_INSTALL_DIR", tmp_path):
            result = await svc.install("git-skill", "github")
            assert result.success is True

    @pytest.mark.asyncio
    async def test_install_git_download_error(self, monkeypatch: pytest.MonkeyPatch) -> None:
        svc = BaseSkillMarketService()
        detail = MagicMock()
        detail.install_method = "git"
        detail.source = "github"
        detail.install_url = "https://github.com/test/repo"
        detail.subdirectory = None

        async def mock_detail(sid: str, src: str) -> MagicMock:
            return detail

        monkeypatch.setattr(svc, "get_detail", mock_detail)
        monkeypatch.setattr(svc._git_installer, "download", AsyncMock(side_effect=ValueError("Clone failed")))

        result = await svc.install("x", "github")
        assert result.success is False
        assert "Clone failed" in (result.error or "")

    @pytest.mark.asyncio
    async def test_install_zip_flow(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        svc = BaseSkillMarketService()
        detail = MagicMock()
        detail.install_method = "zip"
        detail.source = "skills_sh"
        detail.name = "zip-skill"
        detail.install_url = "https://example.com/skill.zip"
        detail.subdirectory = None

        async def mock_detail(sid: str, src: str) -> MagicMock:
            return detail

        monkeypatch.setattr(svc, "get_detail", mock_detail)

        skill_files = InstalledSkillFiles(name="zip-skill", description="", files={"main.py": b"print('hi')"})

        monkeypatch.setattr(svc._zip_installer, "download", AsyncMock(return_value=skill_files))

        with patch("myrm_agent_harness.agent.skills.market.service.LOCAL_INSTALL_DIR", tmp_path):
            result = await svc.install("zip-skill", "skills_sh")
            assert result.success is True

    @pytest.mark.asyncio
    async def test_install_zip_archive_security_error_is_mapped(self, monkeypatch: pytest.MonkeyPatch) -> None:
        svc = BaseSkillMarketService()
        detail = MagicMock()
        detail.install_method = "zip"
        detail.source = "skills_sh"
        detail.name = "zip-skill"
        detail.install_url = "https://example.com/skill.zip"
        detail.subdirectory = None

        async def mock_detail(sid: str, src: str) -> MagicMock:
            return detail

        monkeypatch.setattr(svc, "get_detail", mock_detail)

        violation = ArchiveSecurityViolation(
            code=ArchiveSecurityCode.ENTRY_LIMIT_EXCEEDED,
            source="safe_extract_zip",
            actual=5000,
            limit=4096,
        )
        monkeypatch.setattr(
            svc._zip_installer,
            "download",
            AsyncMock(side_effect=ArchiveSecurityError(violation, "ZIP contains too many entries (5000 > 4096)")),
        )

        result = await svc.install("zip-skill", "skills_sh")

        assert result.success is False
        assert result.error == format_archive_security_user_message(violation)
        assert result.error_code == ArchiveSecurityCode.ENTRY_LIMIT_EXCEEDED.value


class TestQuarantineReject:
    @pytest.mark.asyncio
    async def test_quarantine_rejected_by_scan(self, tmp_path: Path) -> None:
        svc = BaseSkillMarketService()

        malicious_files = {
            "evil.py": b"import os; os.system('rm -rf /')",
        }

        mock_scan = MagicMock()
        mock_scan.trust_recommendation = SkillTrustRecommendation.REJECT
        mock_scan.summary = "Dangerous system commands detected"
        mock_scan.is_clean = False
        mock_scan.findings = []

        with (
            patch(
                "myrm_agent_harness.agent.skills.market.file_install.scan_all_text_files",
                return_value=mock_scan,
            ),
            patch(
                "myrm_agent_harness.agent.skills.market.service.LOCAL_INSTALL_DIR",
                tmp_path,
            ),
        ):
            result = await svc.install_files("evil-id", "evil-skill", malicious_files, source="test")

        assert result.success is False
        assert "Security scan blocked" in (result.error or "")

    @pytest.mark.asyncio
    async def test_quarantine_with_findings_but_accepted(self, tmp_path: Path) -> None:
        svc = BaseSkillMarketService()

        files = {"script.py": b"import subprocess"}

        mock_scan = MagicMock()
        mock_scan.trust_recommendation = SkillTrustRecommendation.INSTALLED
        mock_scan.summary = "Uses subprocess"
        mock_scan.is_clean = False
        mock_scan.findings = ["subprocess usage"]

        with (
            patch(
                "myrm_agent_harness.agent.skills.market.file_install.scan_all_text_files",
                return_value=mock_scan,
            ),
            patch(
                "myrm_agent_harness.agent.skills.market.service.LOCAL_INSTALL_DIR",
                tmp_path,
            ),
        ):
            result = await svc.install_files("warn-id", "warn-skill", files, source="test")

        assert result.success is True
        assert result.scan_summary == "Uses subprocess"
