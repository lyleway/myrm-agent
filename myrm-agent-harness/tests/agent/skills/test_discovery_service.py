"""Unit tests for BaseSkillMarketService (framework-layer skill discovery): construction, search and detail lookup."""

from __future__ import annotations

import asyncio
import time
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from myrm_agent_harness.agent.skills.market.service import (
    BaseSkillMarketService,
    EnrichedSearchResult,
)
from myrm_agent_harness.agent.skills.market.sources.base import SkillSource
from myrm_agent_harness.agent.skills.market.sources.github import GitHubSkillSource
from myrm_agent_harness.backends.skills.market_protocols import SkillSearchResult


def _make_search_result(
    skill_id: str = "test-skill",
    name: str = "Test Skill",
    source: str = "github",
    version: str = "1.0.0",
) -> SkillSearchResult:
    return SkillSearchResult(
        id=skill_id,
        name=name,
        description=f"A test skill: {name}",
        source=source,
        author="test-author",
        install_url=f"https://github.com/test/{skill_id}",
        install_method="git",
        version=version,
    )


class TestBaseSkillMarketServiceInit:
    def test_creates_with_default_sources(self) -> None:
        svc = BaseSkillMarketService()
        source_names = [s.source_name for s in svc._sources]
        assert "clawhub" in source_names
        assert "github" in source_names
        assert "skills_sh" in source_names
        assert "lobehub" in source_names

    def test_creates_with_github_token(self) -> None:
        svc = BaseSkillMarketService(github_token="ghp_test123")
        github_src = next(s for s in svc._sources if s.source_name == "github")
        assert isinstance(github_src, GitHubSkillSource)
        assert github_src._token == "ghp_test123"

    def test_creates_with_skill_store(self) -> None:
        mock_store = MagicMock()
        svc = BaseSkillMarketService(skill_store=mock_store)
        source_names = [s.source_name for s in svc._sources]
        assert "prebuilt" in source_names
        assert source_names[0] == "prebuilt"

    def test_register_source_appends_and_is_idempotent(self) -> None:
        svc = BaseSkillMarketService()
        custom = MagicMock()
        custom.source_name = "custom-source"
        svc.register_source(custom)
        assert any(s.source_name == "custom-source" for s in svc._sources)
        # Registering the same source_name again is a no-op.
        svc.register_source(custom)
        count = sum(1 for s in svc._sources if s.source_name == "custom-source")
        assert count == 1

    def test_unregister_source_removes_and_reports(self) -> None:
        svc = BaseSkillMarketService()
        custom = MagicMock()
        custom.source_name = "custom-source"
        svc.register_source(custom)
        assert svc.unregister_source("custom-source") is True
        assert not any(s.source_name == "custom-source" for s in svc._sources)
        # Unregistering a missing source returns False.
        assert svc.unregister_source("does-not-exist") is False


class TestSearch:
    @pytest.mark.asyncio
    async def test_search_aggregates_from_sources(self) -> None:
        svc = BaseSkillMarketService()
        results_a = [_make_search_result("skill-a", name="Alpha Skill", source="clawhub")]
        results_b = [_make_search_result("skill-b", name="Beta Skill", source="github")]

        source_a = AsyncMock()
        source_a.source_name = "a"
        source_a.search = AsyncMock(return_value=results_a)

        source_b = AsyncMock()
        source_b.source_name = "b"
        source_b.search = AsyncMock(return_value=results_b)

        svc._sources = [source_a, source_b]

        results = await svc.search("test query")
        assert len(results) >= 2
        ids = {r.result.id for r in results}
        assert "skill-a" in ids
        assert "skill-b" in ids

    @pytest.mark.asyncio
    async def test_search_deduplicate_prefers_high_priority_source_deterministically(
        self,
    ) -> None:
        scenarios = (
            (0.02, 0.00),
            (0.00, 0.02),
        )
        for github_delay, skills_sh_delay in scenarios:
            svc = BaseSkillMarketService()
            github_result = _make_search_result("dup-github", name="Shared Skill", source="github")
            skills_sh_result = _make_search_result("dup-skills-sh", name="Shared Skill", source="skills_sh")

            async def github_search(
                _query: str,
                _limit: int,
                *,
                _delay: float = github_delay,
                _result: SkillSearchResult = github_result,
            ) -> list[SkillSearchResult]:
                await asyncio.sleep(_delay)
                return [_result]

            async def skills_sh_search(
                _query: str,
                _limit: int,
                *,
                _delay: float = skills_sh_delay,
                _result: SkillSearchResult = skills_sh_result,
            ) -> list[SkillSearchResult]:
                await asyncio.sleep(_delay)
                return [_result]

            svc._sources = [
                MagicMock(source_name="github", search=github_search),
                MagicMock(source_name="skills_sh", search=skills_sh_search),
            ]

            results = await svc.search(f"shared-{github_delay}-{skills_sh_delay}")
            assert len(results) == 1
            assert results[0].result.name == "Shared Skill"
            assert results[0].result.source == "skills_sh"

    @pytest.mark.asyncio
    async def test_search_cache_hit(self) -> None:
        svc = BaseSkillMarketService()
        cached_results = [_make_search_result("cached")]
        svc._search_cache["test"] = (time.time(), cached_results)

        results = await svc.search("test")
        assert len(results) == 1
        assert results[0].result.id == "cached"

    @pytest.mark.asyncio
    async def test_search_cache_expired(self) -> None:
        svc = BaseSkillMarketService()
        old_results = [_make_search_result("old")]
        svc._search_cache["test"] = (time.time() - 600, old_results)

        new_result = _make_search_result("new")

        async def mock_search(query: str, limit: int) -> list[SkillSearchResult]:
            return [new_result]

        svc._sources = [MagicMock(source_name="mock", search=mock_search)]
        results = await svc.search("test")
        ids = {r.result.id for r in results}
        assert "new" in ids

    @pytest.mark.asyncio
    async def test_search_enriches_with_installed_versions(self) -> None:
        svc = BaseSkillMarketService()
        cached_results = [_make_search_result("my-skill", name="My Skill", version="2.0.0")]
        svc._search_cache["query"] = (time.time(), cached_results)

        results = await svc.search("query", installed_versions_map={"my skill": "1.0.0"})
        assert len(results) == 1
        assert results[0].installed_version == "1.0.0"
        assert results[0].upgrade_available is True

    @pytest.mark.asyncio
    async def test_search_source_failure_graceful(self) -> None:
        svc = BaseSkillMarketService()

        async def fail_search(query: str, limit: int) -> list[SkillSearchResult]:
            raise RuntimeError("Network error")

        async def ok_search(query: str, limit: int) -> list[SkillSearchResult]:
            return [_make_search_result("ok")]

        svc._sources = [
            MagicMock(source_name="bad", search=fail_search),
            MagicMock(source_name="good", search=ok_search),
        ]
        results = await svc.search("test")
        assert len(results) >= 1

    @pytest.mark.asyncio
    async def test_search_cache_eviction(self) -> None:
        svc = BaseSkillMarketService()
        for i in range(101):
            svc._search_cache[f"q{i}"] = (time.time(), [])

        async def mock_search(query: str, limit: int) -> list[SkillSearchResult]:
            return [_make_search_result("new")]

        svc._sources = [MagicMock(source_name="mock", search=mock_search)]
        await svc.search("new_query")
        assert len(svc._search_cache) <= 101


class TestEnrichedSearchResult:
    def test_default_values(self) -> None:
        r = EnrichedSearchResult(result=_make_search_result())
        assert r.installed_version == ""
        assert r.upgrade_available is False

    def test_with_upgrade(self) -> None:
        r = EnrichedSearchResult(
            result=_make_search_result(),
            installed_version="1.0",
            upgrade_available=True,
        )
        assert r.upgrade_available is True


class TestGetDetail:
    @pytest.mark.asyncio
    async def test_get_detail_from_cache(self) -> None:
        svc = BaseSkillMarketService()
        cached_result = _make_search_result("cached-skill", source="github")
        svc._search_cache["q"] = (time.time(), [cached_result])

        detail = await svc.get_detail("cached-skill", "github")
        assert detail is not None
        assert detail.id == "cached-skill"

    @pytest.mark.asyncio
    async def test_get_detail_from_source(self) -> None:
        svc = BaseSkillMarketService()
        expected = _make_search_result("remote-skill", source="clawhub")

        source_mock = AsyncMock()
        source_mock.source_name = "clawhub"
        source_mock.get_detail = AsyncMock(return_value=expected)
        svc._sources = [source_mock]

        detail = await svc.get_detail("remote-skill", "clawhub")
        assert detail is not None
        assert detail.id == "remote-skill"

    @pytest.mark.asyncio
    async def test_get_detail_not_found(self) -> None:
        svc = BaseSkillMarketService()
        source_mock = AsyncMock()
        source_mock.source_name = "github"
        source_mock.get_detail = AsyncMock(return_value=None)
        svc._sources = [source_mock]

        detail = await svc.get_detail("missing", "lobehub")
        assert detail is None


class TestEnrichEdgeCases:
    @pytest.mark.asyncio
    async def test_enrich_installed_version_without_remote_version(self) -> None:
        svc = BaseSkillMarketService()
        result = _make_search_result("no-ver", name="No Version", version="")
        svc._search_cache["q"] = (time.time(), [result])

        enriched = await svc.search("q", installed_versions_map={"no version": "1.0.0"})
        assert len(enriched) == 1
        assert enriched[0].installed_version == "1.0.0"
        assert enriched[0].upgrade_available is False

    @pytest.mark.asyncio
    async def test_enrich_no_installed_version(self) -> None:
        svc = BaseSkillMarketService()
        result = _make_search_result("fresh", name="Fresh Skill")
        svc._search_cache["q"] = (time.time(), [result])

        # Non-empty map but the skill name is absent -> falls to the else branch.
        enriched = await svc.search("q", installed_versions_map={"other": "1.0.0"})
        assert len(enriched) == 1
        assert enriched[0].installed_version == ""
        assert enriched[0].upgrade_available is False


class TestSearchTimeout:
    @pytest.mark.asyncio
    async def test_search_source_timeout_graceful(self) -> None:
        svc = BaseSkillMarketService()

        async def slow_search(query: str, limit: int) -> list[SkillSearchResult]:
            await asyncio.sleep(100)
            return []

        async def fast_search(query: str, limit: int) -> list[SkillSearchResult]:
            return [_make_search_result("fast")]

        svc._sources = [
            MagicMock(source_name="slow", search=slow_search),
            MagicMock(source_name="fast", search=fast_search),
        ]

        with patch("myrm_agent_harness.agent.skills.market.service.SEARCH_TIMEOUT", 0.01):
            results = await svc.search("test")

        assert len(results) >= 1
        ids = {r.result.id for r in results}
        assert "fast" in ids

    @pytest.mark.asyncio
    async def test_search_source_exception_graceful(self) -> None:
        svc = BaseSkillMarketService()

        async def ok_search(query: str, limit: int) -> list[SkillSearchResult]:
            return [_make_search_result("ok", name="OK")]

        svc._sources = [
            MagicMock(source_name="failing", search=ok_search),
            MagicMock(source_name="ok", search=ok_search),
        ]

        # _search_source swallows Exception internally; force the outer
        # defensive branch by making it raise for the failing source only.
        async def failing_search_source(source: SkillSource, query: str, limit: int) -> list[SkillSearchResult]:
            if source.source_name == "failing":
                raise RuntimeError("boom")
            return [_make_search_result("ok", name="OK")]

        with patch.object(svc, "_search_source", side_effect=failing_search_source):
            results = await svc.search("test")

        ids = {r.result.id for r in results}
        assert "ok" in ids


class TestSearchBrowseMode:
    @pytest.mark.asyncio
    async def test_browse_empty_query_uses_prebuilt_only(self) -> None:
        svc = BaseSkillMarketService()

        prebuilt_src = AsyncMock()
        prebuilt_src.source_name = "prebuilt"
        prebuilt_src.search = AsyncMock(return_value=[_make_search_result("pb", name="Prebuilt")])

        github_src = AsyncMock()
        github_src.source_name = "github"
        github_src.search = AsyncMock(return_value=[_make_search_result("gh", name="GitHub")])

        svc._sources = [prebuilt_src, github_src]

        await svc.search("")
        github_src.search.assert_not_awaited()
