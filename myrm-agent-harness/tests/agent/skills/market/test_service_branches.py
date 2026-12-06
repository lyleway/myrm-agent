"""Unit tests for the remaining branches of the skill market service.

[INPUT]
- myrm_agent_harness.agent.skills.market.service

[OUTPUT]
- pytest suite covering install-error classification, search cache eviction,
  plugin preview parsing, prerequisites merging, URL installs and cascade
  uninstall.

[POS]
myrm-agent-harness/tests/agent/skills/market/test_service_branches.py
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from myrm_agent_harness.agent.plugins.manifest import PLUGIN_SCHEMA
from myrm_agent_harness.agent.skills.market import file_uninstall as uninstall_mod
from myrm_agent_harness.agent.skills.market.file_install import resolve_install_error
from myrm_agent_harness.agent.skills.market.service import BaseSkillMarketService
from myrm_agent_harness.backends.skills.local_skill_id import local_skill_id_from_path
from myrm_agent_harness.backends.skills.market_protocols import SkillSearchResult
from tests.support.market_install_stubs import async_return, skill_md


class _StubSource:
    """A skill source that finds nothing; a test overrides `search` to make it slow, broken or counting."""

    source_name = "custom"

    async def search(self, query: str, limit: int = 10) -> list[SkillSearchResult]:
        return []

    async def get_detail(self, skill_id: str) -> SkillSearchResult | None:
        return None


def _downloaded(name: str, files: dict[str, bytes]) -> object:
    from types import SimpleNamespace

    return SimpleNamespace(name=name, description="from archive", files=files, version="1.0.0")


def _detail(**kwargs: object) -> SkillSearchResult:
    payload: dict[str, object] = {
        "id": "acme/skills/pdf",
        "name": "pdf",
        "description": "d",
        "source": "github",
        "author": "acme",
        "install_url": "https://github.com/acme/skills.git",
        "install_method": "git",
    }
    payload.update(kwargs)
    return SkillSearchResult(**payload)  # type: ignore[arg-type]


class TestResolveInstallError:
    def test_unclassified_error_returns_empty_code(self) -> None:
        assert resolve_install_error(ValueError("plain failure")) == ("plain failure", "")

    def test_category_bucket_collision(self) -> None:
        from myrm_agent_harness.backends.skills.scanning.path_security import (
            CategoryBucketCollisionError,
        )

        assert resolve_install_error(CategoryBucketCollisionError("clash")) == ("clash", "CATEGORY_BUCKET_COLLISION")

    def test_path_redirect_attack(self) -> None:
        from myrm_agent_harness.backends.skills.scanning.path_security import (
            PathRedirectSecurityError,
        )

        assert resolve_install_error(PathRedirectSecurityError("redirect"))[1] == "PATH_REDIRECT_ATTACK"


class TestSearchCache:
    @pytest.mark.asyncio
    async def test_evicts_oldest_entry_at_capacity(self, service: BaseSkillMarketService) -> None:
        from myrm_agent_harness.agent.skills.market.service import CACHE_MAX_ENTRIES

        service._sources = [_StubSource()]
        service._search_cache.clear()

        for i in range(CACHE_MAX_ENTRIES):
            await service.search(f"q{i}", limit=5)
        assert len(service._search_cache) == CACHE_MAX_ENTRIES

        await service.search("overflow", limit=5)
        assert len(service._search_cache) == CACHE_MAX_ENTRIES

    @pytest.mark.asyncio
    async def test_timed_out_source_is_skipped(self, service: BaseSkillMarketService) -> None:
        import asyncio

        import myrm_agent_harness.agent.skills.market.service as service_mod

        class _Slow(_StubSource):
            async def search(self, query: str, limit: int = 10) -> list[SkillSearchResult]:
                await asyncio.sleep(30)
                return []

        service._sources = [_Slow()]
        with patch.object(service_mod, "SEARCH_TIMEOUT", 0.05):
            assert await service.search("q", limit=5) == []

    @pytest.mark.asyncio
    async def test_source_error_is_skipped(self, service: BaseSkillMarketService) -> None:
        import myrm_agent_harness.agent.skills.market.service as service_mod

        class _Broken(_StubSource):
            async def search(self, query: str, limit: int = 10) -> list[SkillSearchResult]:
                raise RuntimeError("offline")

        service._sources = [_Broken()]
        with patch.object(service, "_search_source", side_effect=RuntimeError("boom")):
            assert await service.search("q", limit=5) == []
        assert service_mod is not None

    @pytest.mark.asyncio
    async def test_blank_query_browses_without_hitting_sources(self, service: BaseSkillMarketService) -> None:
        class _Counting(_StubSource):
            calls = 0

            async def search(self, query: str, limit: int = 10) -> list[SkillSearchResult]:
                self.calls += 1
                return []

        source = _Counting()
        service._sources = [source]
        service._search_cache.clear()

        assert await service.search("   ", limit=5) == []
        assert source.calls == 0


class TestPreviewExtras:
    @pytest.mark.asyncio
    async def test_preview_detects_agent_plugin(self, service: BaseSkillMarketService) -> None:
        files = {
            "plugin.json": json.dumps({"name": "pdfsuite", "version": "1.0.0", "$schema": PLUGIN_SCHEMA}).encode(),
            "SKILL.md": skill_md("pdfsuite"),
            "skills/extract/SKILL.md": skill_md("extract"),
        }
        with (
            patch.object(BaseSkillMarketService, "get_detail", return_value=_detail()),
            patch.object(type(service._git_installer), "download", new=async_return(_downloaded("pdf", files))),
            patch("myrm_agent_harness.agent.skills.market.preview.scan_all_text_files") as scan,
        ):
            from types import SimpleNamespace

            scan.return_value = SimpleNamespace(findings=[], is_clean=True)
            preview = await service.preview("acme/skills/pdf", "github")

        assert preview.package_type == "agent_plugin"
        assert preview.installed_skills == ["extract"]

    @pytest.mark.asyncio
    async def test_preview_merges_prerequisites_from_manifest_and_file(self, service: BaseSkillMarketService) -> None:
        files = {
            "SKILL.md": skill_md(),
            "requirements.json": json.dumps({"binaries": ["git"]}).encode(),
        }
        detail = _detail(extra_manifest={"requirements": {"env": ["TOKEN"]}})
        report = type("R", (), {"to_dict": lambda self: {"missing_env": ["TOKEN"], "missing_binaries": ["git"]}})()
        with (
            patch.object(BaseSkillMarketService, "get_detail", return_value=detail),
            patch.object(type(service._git_installer), "download", new=async_return(_downloaded("pdf", files))),
            patch("myrm_agent_harness.agent.skills.market.preview.scan_all_text_files") as scan,
            patch(
                "myrm_agent_harness.backends.skills.prerequisites.check_skill_prerequisites",
                return_value=report,
            ) as check,
        ):
            from types import SimpleNamespace

            scan.return_value = SimpleNamespace(findings=[], is_clean=True)
            preview = await service.preview("acme/skills/pdf", "github")

        assert preview.prerequisites == {"missing_env": ["TOKEN"], "missing_binaries": ["git"]}
        assert check.call_args.args[1] == {"env": ["TOKEN"], "binaries": ["git"]}

    @pytest.mark.asyncio
    async def test_preview_survives_malformed_requirements_json(self, service: BaseSkillMarketService) -> None:
        files = {"SKILL.md": skill_md(), "requirements.json": b"{not json"}
        with (
            patch.object(BaseSkillMarketService, "get_detail", return_value=_detail()),
            patch.object(type(service._git_installer), "download", new=async_return(_downloaded("pdf", files))),
            patch("myrm_agent_harness.agent.skills.market.preview.scan_all_text_files") as scan,
        ):
            from types import SimpleNamespace

            scan.return_value = SimpleNamespace(findings=[], is_clean=True)
            preview = await service.preview("acme/skills/pdf", "github")

        assert preview.prerequisites is None

    @pytest.mark.asyncio
    async def test_preview_rejects_unsupported_install_method(self, service: BaseSkillMarketService) -> None:
        with (
            patch.object(
                BaseSkillMarketService,
                "get_detail",
                return_value=_detail(install_method="svn"),
            ),
            pytest.raises(ValueError, match="Unsupported install method"),
        ):
            await service.preview("acme/skills/pdf", "github")


class TestInstallFromUrl:
    @pytest.mark.asyncio
    async def test_rejects_unparseable_url(self, service: BaseSkillMarketService) -> None:
        result = await service.install_from_url("")
        assert result.success is False
        assert result.error

    @pytest.mark.asyncio
    async def test_reports_download_failure(self, service: BaseSkillMarketService) -> None:
        with patch.object(
            type(service._git_installer),
            "download",
            new=AsyncMock(side_effect=ValueError("clone refused")),
        ):
            result = await service.install_from_url("https://github.com/acme/skills")

        assert result.success is False
        assert "clone refused" in (result.error or "")

    @pytest.mark.asyncio
    async def test_emits_resolving_stage(self, service: BaseSkillMarketService) -> None:
        stages: list[tuple[str, str]] = []
        with patch.object(
            type(service._git_installer),
            "download",
            new=AsyncMock(side_effect=ValueError("clone refused")),
        ):
            await service.install_from_url(
                "https://github.com/acme/skills",
                progress_callback=lambda _sid, stage, msg: stages.append((stage, msg)),
            )

        assert ("resolving", "Parsing URL...") in stages
        assert ("downloading", "Cloning repository...") in stages


class TestCascadeUninstall:
    @pytest.mark.asyncio
    async def test_removes_children_of_parent_plugin(
        self,
        service: BaseSkillMarketService,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        import myrm_agent_harness.agent.skills.market.service as service_mod

        install_dir = tmp_path / "skills"
        install_dir.mkdir()
        target = install_dir / "pdf"
        target.mkdir()
        (target / "SKILL.md").write_text("x")
        (install_dir / "child").mkdir()
        (install_dir / "unrelated").mkdir()

        monkeypatch.setattr(service_mod, "LOCAL_INSTALL_DIR", install_dir)
        monkeypatch.setattr(
            uninstall_mod,
            "read_origin",
            lambda path: {"parent_plugin": "pdf"} if path.name == "child" else {},
        )
        skill_id = local_skill_id_from_path(target)

        with patch.object(uninstall_mod, "read_receipt_file", return_value=None):
            result = await service.uninstall(skill_id)

        assert result.success is True
        assert not (install_dir / "child").exists()
        assert (install_dir / "unrelated").exists()
        assert not target.exists()

    @pytest.mark.asyncio
    async def test_reports_removal_failure(
        self,
        service: BaseSkillMarketService,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        import myrm_agent_harness.agent.skills.market.service as service_mod

        install_dir = tmp_path / "skills"
        install_dir.mkdir()
        target = install_dir / "pdf"
        target.mkdir()
        (target / "SKILL.md").write_text("x")

        monkeypatch.setattr(service_mod, "LOCAL_INSTALL_DIR", install_dir)
        monkeypatch.setattr(uninstall_mod, "read_origin", lambda path: {})
        skill_id = local_skill_id_from_path(target)

        with (
            patch.object(uninstall_mod, "read_receipt_file", return_value=None),
            patch("myrm_agent_harness.agent.skills.market.file_uninstall.shutil.rmtree", side_effect=OSError("locked")),
        ):
            result = await service.uninstall(skill_id)

        assert result.success is False
        assert "Failed to remove skill directory" in (result.error or "")

    @pytest.mark.asyncio
    async def test_a_rejected_target_keeps_its_child_skills(
        self,
        service: BaseSkillMarketService,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        import myrm_agent_harness.agent.skills.market.service as service_mod

        install_dir = tmp_path / "skills"
        install_dir.mkdir()
        elsewhere = tmp_path / "elsewhere" / "pdf"
        elsewhere.mkdir(parents=True)
        target = install_dir / "pdf"
        target.symlink_to(elsewhere, target_is_directory=True)
        (install_dir / "child").mkdir()

        monkeypatch.setattr(service_mod, "LOCAL_INSTALL_DIR", install_dir)
        monkeypatch.setattr(
            uninstall_mod,
            "read_origin",
            lambda path: {"parent_plugin": "pdf"} if path.name == "child" else {},
        )
        skill_id = local_skill_id_from_path(target)

        with patch.object(uninstall_mod, "read_receipt_file", return_value=None):
            result = await service.uninstall(skill_id)

        assert result.success is False
        assert "Failed to remove skill directory" in (result.error or "")
        assert (install_dir / "child").exists()
        assert elsewhere.exists()

    @pytest.mark.asyncio
    async def test_rejects_unknown_local_id(
        self,
        service: BaseSkillMarketService,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        import myrm_agent_harness.agent.skills.market.service as service_mod

        install_dir = tmp_path / "skills"
        install_dir.mkdir()
        monkeypatch.setattr(service_mod, "LOCAL_INSTALL_DIR", install_dir)

        result = await service.uninstall("local::" + "0" * 16)
        assert result.success is False
        assert "not found" in (result.error or "")
