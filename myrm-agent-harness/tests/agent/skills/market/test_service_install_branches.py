"""Unit tests for the quarantine install branches of the skill market service.

[INPUT]
- myrm_agent_harness.agent.skills.market.service

[OUTPUT]
- pytest suite covering plugin sub-skill unpacking, atomic replace rollback,
  unsafe install targets and unsafe skill names.

[POS]
myrm-agent-harness/tests/agent/skills/market/test_service_install_branches.py
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from myrm_agent_harness.agent.plugins.manifest import PLUGIN_SCHEMA
from myrm_agent_harness.agent.skills.market.service import BaseSkillMarketService
from tests.support.market_install_stubs import skill_md


class TestQuarantineInstallBranches:
    @pytest.mark.asyncio
    async def test_unpacks_plugin_sub_skills(
        self,
        service: BaseSkillMarketService,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        import myrm_agent_harness.agent.skills.market.service as service_mod

        install_dir = tmp_path / "skills"
        install_dir.mkdir()
        monkeypatch.setattr(service_mod, "LOCAL_INSTALL_DIR", install_dir)
        monkeypatch.setattr(
            "myrm_agent_harness.agent.skills.market.file_install.write_receipt_file", lambda *a, **k: None
        )

        files = {
            "plugin.json": json.dumps({"name": "pdfsuite", "version": "1.0.0", "$schema": PLUGIN_SCHEMA}).encode(),
            "SKILL.md": skill_md("pdfsuite"),
            "skills/extract/SKILL.md": skill_md("extract"),
        }
        result = await service.install_files("acme/skills/pdfsuite", "pdfsuite", files, source="github")

        assert result.success is True
        assert (install_dir / "pdfsuite" / "plugin.json").exists()
        assert (install_dir / "extract" / "SKILL.md").exists()
        assert "extract" in result.installed_skills

    @pytest.mark.asyncio
    async def test_survives_broken_plugin_manifest(
        self,
        service: BaseSkillMarketService,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        import myrm_agent_harness.agent.skills.market.service as service_mod

        install_dir = tmp_path / "skills"
        install_dir.mkdir()
        monkeypatch.setattr(service_mod, "LOCAL_INSTALL_DIR", install_dir)
        monkeypatch.setattr(
            "myrm_agent_harness.agent.skills.market.file_install.write_receipt_file", lambda *a, **k: None
        )

        files = {"plugin.json": b"{not json", "SKILL.md": skill_md("broken")}
        result = await service.install_files("acme/skills/broken", "broken", files, source="github")

        assert result.success is True
        assert (install_dir / "broken" / "SKILL.md").exists()

    @pytest.mark.asyncio
    async def test_plugin_unpack_failure_propagates_and_installs_nothing(
        self,
        service: BaseSkillMarketService,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        import myrm_agent_harness.agent.skills.market.service as service_mod

        install_dir = tmp_path / "skills"
        install_dir.mkdir()
        monkeypatch.setattr(service_mod, "LOCAL_INSTALL_DIR", install_dir)
        caplog.set_level("WARNING")

        files = {"plugin.json": b"{}", "SKILL.md": skill_md("pdfsuite")}
        with (
            patch(
                "myrm_agent_harness.agent.plugins.parser.AgentPluginParser.parse_files",
                side_effect=RuntimeError("boom"),
            ),
            pytest.raises(RuntimeError, match="boom"),
        ):
            await service.install_files("acme/skills/pdfsuite", "pdfsuite", files, source="github")

        assert list(install_dir.iterdir()) == []
        assert "Failed to unpack Agent Plugin sub-skills for pdfsuite" in caplog.text

    @pytest.mark.asyncio
    async def test_reuses_existing_install_and_reads_current_version(
        self,
        service: BaseSkillMarketService,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        import myrm_agent_harness.agent.skills.market.service as service_mod

        install_dir = tmp_path / "skills"
        install_dir.mkdir()
        existing = install_dir / "pdf"
        existing.mkdir()
        (existing / "SKILL.md").write_bytes(skill_md("pdf", "0.9.0"))
        monkeypatch.setattr(service_mod, "LOCAL_INSTALL_DIR", install_dir)
        monkeypatch.setattr(
            "myrm_agent_harness.agent.skills.market.file_install.write_receipt_file", lambda *a, **k: None
        )

        result = await service.install_files(
            "acme/skills/pdf", "pdf", {"SKILL.md": skill_md("pdf", "1.0.0")}, source="github"
        )

        assert result.success is True
        assert b"1.0.0" in (install_dir / "pdf" / "SKILL.md").read_bytes()

    @pytest.mark.asyncio
    async def test_blocks_downgrade_without_allow_flag(
        self,
        service: BaseSkillMarketService,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        import myrm_agent_harness.agent.skills.market.service as service_mod

        install_dir = tmp_path / "skills"
        install_dir.mkdir()
        existing = install_dir / "pdf"
        existing.mkdir()
        (existing / "SKILL.md").write_bytes(skill_md("pdf", "2.0.0"))
        monkeypatch.setattr(service_mod, "LOCAL_INSTALL_DIR", install_dir)
        monkeypatch.setattr(
            "myrm_agent_harness.agent.skills.market.file_install.write_receipt_file", lambda *a, **k: None
        )

        result = await service.install_files(
            "acme/skills/pdf", "pdf", {"SKILL.md": skill_md("pdf", "1.0.0")}, source="github"
        )

        assert result.success is False
        assert b"2.0.0" in (existing / "SKILL.md").read_bytes()

    @pytest.mark.asyncio
    async def test_skips_path_escape_entries(
        self,
        service: BaseSkillMarketService,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        import myrm_agent_harness.agent.skills.market.service as service_mod

        install_dir = tmp_path / "skills"
        install_dir.mkdir()
        monkeypatch.setattr(service_mod, "LOCAL_INSTALL_DIR", install_dir)
        monkeypatch.setattr(
            "myrm_agent_harness.agent.skills.market.file_install.write_receipt_file", lambda *a, **k: None
        )

        result = await service.install_files(
            "acme/skills/pdf",
            "pdf",
            {"SKILL.md": skill_md(), "../escape.md": b"nope"},
            source="github",
        )

        assert result.success is True
        assert not (install_dir / "escape.md").exists()

    @pytest.mark.asyncio
    async def test_reports_scan_findings(
        self,
        service: BaseSkillMarketService,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        import myrm_agent_harness.agent.skills.market.service as service_mod

        install_dir = tmp_path / "skills"
        install_dir.mkdir()
        monkeypatch.setattr(service_mod, "LOCAL_INSTALL_DIR", install_dir)
        monkeypatch.setattr(
            "myrm_agent_harness.agent.skills.market.file_install.write_receipt_file", lambda *a, **k: None
        )

        from myrm_agent_harness.backends.skills.scanning.scanner import (
            ScanFinding,
            ScanResult,
            ScanSeverity,
        )

        dirty = ScanResult(
            skill_name="pdf",
            findings=[
                ScanFinding(
                    threat_type="test_note",
                    severity=ScanSeverity.LOW,
                    description="suspicious note",
                    line_number=1,
                )
            ],
        )
        with patch(
            "myrm_agent_harness.agent.skills.market.file_install.scan_all_text_files",
            return_value=dirty,
        ):
            result = await service.install_files("acme/skills/pdf", "pdf", {"SKILL.md": skill_md()}, source="github")

        assert result.success is True
        assert result.scan_summary


class TestUnsafeInstallTarget:
    @pytest.mark.asyncio
    async def test_symlinked_target_is_rejected_cleanly(
        self,
        service: BaseSkillMarketService,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """安装目标是符号链接时返回结构化失败，而不是抛出 500。"""
        import myrm_agent_harness.agent.skills.market.service as service_mod

        install_dir = tmp_path / "skills"
        install_dir.mkdir()
        real = install_dir / "real"
        real.mkdir()
        (real / "keep.txt").write_text("original")
        (install_dir / "pdf").symlink_to(real, target_is_directory=True)
        monkeypatch.setattr(service_mod, "LOCAL_INSTALL_DIR", install_dir)
        monkeypatch.setattr(
            "myrm_agent_harness.agent.skills.market.file_install.write_receipt_file", lambda *a, **k: None
        )

        result = await service.install_files("acme/skills/pdf", "pdf", {"SKILL.md": skill_md()}, source="github")

        assert result.success is False
        assert result.error_code == "PATH_REDIRECT_ATTACK"
        assert (real / "keep.txt").read_text() == "original"

    @pytest.mark.asyncio
    async def test_rejection_emits_progress_stage(
        self,
        service: BaseSkillMarketService,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        import myrm_agent_harness.agent.skills.market.service as service_mod

        install_dir = tmp_path / "skills"
        install_dir.mkdir()
        real = install_dir / "real"
        real.mkdir()
        (install_dir / "pdf").symlink_to(real, target_is_directory=True)
        monkeypatch.setattr(service_mod, "LOCAL_INSTALL_DIR", install_dir)
        monkeypatch.setattr(
            "myrm_agent_harness.agent.skills.market.file_install.write_receipt_file", lambda *a, **k: None
        )
        stages: list[tuple[str, str]] = []

        await service.install_files(
            "acme/skills/pdf",
            "pdf",
            {"SKILL.md": skill_md()},
            source="github",
            progress_callback=lambda _sid, stage, _msg: stages.append((stage, _msg)),
        )

        assert any(stage == "rejected" for stage, _ in stages)


class TestUnsafeSkillNames:
    @pytest.mark.parametrize(
        "name",
        ["", ".", "..", "a/b", "a\\b", "/abs/path", "../escape", "sub/../../x"],
    )
    @pytest.mark.asyncio
    async def test_rejects_unsafe_names_cleanly(self, service: BaseSkillMarketService, name: str) -> None:
        result = await service.install_files("evil/id", name, {"SKILL.md": skill_md()}, source="github")
        assert result.success is False
        assert result.error_code == "INVALID_SKILL_NAME"

    @pytest.mark.parametrize("name", ["pdf", "my skill", "技能-1.0", "a.b_c"])
    def test_accepts_legitimate_names(self, name: str) -> None:
        from myrm_agent_harness.agent.skills.market.file_install import is_safe_skill_dir_name

        assert is_safe_skill_dir_name(name) is True

    @pytest.mark.asyncio
    async def test_rejection_emits_progress_stage(self, service: BaseSkillMarketService) -> None:
        stages: list[str] = []
        await service.install_files(
            "evil/id",
            "../escape",
            {"SKILL.md": skill_md()},
            source="github",
            progress_callback=lambda _sid, stage, _msg: stages.append(stage),
        )
        assert stages == ["rejected"]
