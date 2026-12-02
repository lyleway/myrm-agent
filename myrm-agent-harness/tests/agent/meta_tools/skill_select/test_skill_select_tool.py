"""Tests for skill_select_tool: reload summary and loaded-skill deduplication."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from myrm_agent_harness.agent.meta_tools.skills.select.skill_document_loader import (
    build_reload_summary,
)
from myrm_agent_harness.agent.meta_tools.skills.select.skill_select_tool import (
    create_select_skill_tool,
)
from myrm_agent_harness.backends.skills.stats_collector import SkillStatsCollector
from myrm_agent_harness.backends.skills.types import MCPSkillData, SkillMetadata

_DEFAULT_TOOLS = ["tool_a", "tool_b"]


def _make_mcp_skill(
    name: str = "test_mcp_skill",
    tools: list[str] | None = None,
    tool_schemas: dict[str, dict[str, object]] | None = None,
) -> SkillMetadata:
    resolved_tools = tools if tools is not None else list(_DEFAULT_TOOLS)
    resolved_schemas: dict[str, dict[str, object]] = (
        tool_schemas if tool_schemas is not None else {t: {"type": "object"} for t in resolved_tools}
    )
    return SkillMetadata(
        name=name,
        description="Test MCP skill",
        mcp=MCPSkillData(
            server="test_server",
            tools=resolved_tools,
            config=[],
            tool_schemas=resolved_schemas,
        ),
    )


def _make_storage_skill(name: str = "test_storage_skill") -> SkillMetadata:
    return SkillMetadata(
        name=name,
        description="Test storage skill",
        storage_skill_id="storage_123",
        storage_path="/skills/test",
    )


class TestBuildReloadSummary:
    """Tests for build_reload_summary function."""

    def test_mcp_skill_includes_tool_names(self) -> None:
        skill = _make_mcp_skill(tools=["search_tool", "fetch_tool", "parse_tool"])
        result = build_reload_summary(skill)

        assert "already loaded" in result
        assert "search_tool" in result
        assert "fetch_tool" in result
        assert "parse_tool" in result

    def test_mcp_skill_limits_tool_names_to_20(self) -> None:
        tools = [f"tool_{i}" for i in range(30)]
        skill = _make_mcp_skill(tools=tools)
        result = build_reload_summary(skill)

        assert "tool_0" in result
        assert "tool_19" in result
        assert "tool_20" not in result

    def test_non_mcp_skill_no_tools_section(self) -> None:
        skill = _make_storage_skill()
        result = build_reload_summary(skill)

        assert "already loaded" in result
        assert "Available tools" not in result

    def test_mcp_skill_empty_tools_list(self) -> None:
        skill = _make_mcp_skill(tools=[])
        result = build_reload_summary(skill)

        assert "already loaded" in result
        assert "Available tools" not in result

    def test_output_contains_skill_name(self) -> None:
        skill = _make_mcp_skill(name="my_custom_skill")
        result = build_reload_summary(skill)

        assert "my_custom_skill" in result

    def test_output_suggests_bash_execution(self) -> None:
        skill = _make_mcp_skill()
        result = build_reload_summary(skill)

        assert "bash_code_execute_tool" in result

    def test_output_points_mcp_docs_at_file_read(self) -> None:
        """MCP docs live under /mcp/, which skill_select(file_path=) cannot reach."""
        skill = _make_mcp_skill()
        result = build_reload_summary(skill)

        assert "file_read_tool" in result
        assert "/mcp/" in result
        assert "skill_select_tool(file_path=...)" not in result

    def test_output_points_storage_skills_at_file_path(self) -> None:
        skill = _make_storage_skill()
        result = build_reload_summary(skill)

        assert "file_path" in result


class TestCreateSelectSkillToolDeduplication:
    """Tests for loaded-skill deduplication in select_skill_func."""

    @pytest.mark.asyncio
    async def test_first_load_returns_full_sop(self) -> None:
        skill = _make_mcp_skill(name="mcp_search_skill")
        backend = AsyncMock()

        with (
            patch(
                "myrm_agent_harness.agent.skill_agent.context.get_loaded_skills",
                return_value=[],
            ),
            patch(
                "myrm_agent_harness.agent.meta_tools.skills.select.skill_select_tool.get_skill_document",
                return_value="# Full SOP document\nStep 1: Do this\nStep 2: Do that",
            ) as mock_get_doc,
            patch(
                "myrm_agent_harness.agent.skill_agent.context.add_loaded_skill",
            ) as mock_add,
        ):
            tool = create_select_skill_tool([skill], backend)
            result = await tool.ainvoke({"skill_names": ["mcp_search_skill"], "reason": "testing"})

            mock_get_doc.assert_called_once()
            mock_add.assert_called_once_with(skill)
            assert "Full SOP document" in result

    @pytest.mark.asyncio
    async def test_reload_returns_summary(self) -> None:
        skill = _make_mcp_skill(name="mcp_search_skill", tools=["search_api"])
        backend = AsyncMock()

        with (
            patch(
                "myrm_agent_harness.agent.skill_agent.context.get_loaded_skills",
                return_value=[skill],
            ),
            patch(
                "myrm_agent_harness.agent.meta_tools.skills.select.skill_select_tool.get_skill_document",
            ) as mock_get_doc,
        ):
            tool = create_select_skill_tool([skill], backend)
            result = await tool.ainvoke({"skill_names": ["mcp_search_skill"], "reason": "testing"})

            mock_get_doc.assert_not_called()
            assert "already loaded" in result
            assert "search_api" in result

    @pytest.mark.asyncio
    async def test_nonexistent_skill_returns_error(self) -> None:
        skill = _make_mcp_skill(name="existing_skill")
        backend = AsyncMock()

        with patch(
            "myrm_agent_harness.agent.skill_agent.context.get_loaded_skills",
            return_value=[],
        ):
            tool = create_select_skill_tool([skill], backend)
            result = await tool.ainvoke({"skill_names": ["nonexistent_skill"], "reason": "testing"})

            assert "not found" in result

    @pytest.mark.asyncio
    async def test_mixed_first_load_and_reload(self) -> None:
        skill_a = _make_mcp_skill(name="skill_a", tools=["tool_a"])
        skill_b = _make_mcp_skill(name="skill_b", tools=["tool_b"])
        backend = AsyncMock()

        with (
            patch(
                "myrm_agent_harness.agent.skill_agent.context.get_loaded_skills",
                return_value=[skill_a],
            ),
            patch(
                "myrm_agent_harness.agent.meta_tools.skills.select.skill_select_tool.get_skill_document",
                return_value="# skill_b Full SOP",
            ),
            patch(
                "myrm_agent_harness.agent.skill_agent.context.add_loaded_skill",
            ),
        ):
            tool = create_select_skill_tool([skill_a, skill_b], backend)
            result = await tool.ainvoke({"skill_names": ["skill_a", "skill_b"], "reason": "testing"})

            assert "already loaded" in result
            assert "skill_b Full SOP" in result


@pytest.fixture
def usage_collector(tmp_path: Path) -> Iterator[SkillStatsCollector]:
    """An open run scope writing to a throw-away ``.stats.json`` store."""
    from myrm_agent_harness.backends.skills.usage_recorder import begin_skill_run_usage, set_stats_collector

    collector = SkillStatsCollector()
    set_stats_collector(collector)
    begin_skill_run_usage()
    yield collector
    begin_skill_run_usage()  # drop whatever a failing test left pending
    set_stats_collector(None)


def _storage_skill(tmp_path: Path, name: str) -> SkillMetadata:
    skill_dir = tmp_path / name
    skill_dir.mkdir()
    (skill_dir / "SKILL.md").write_text(f"# {name}\n")
    return SkillMetadata(
        name=name,
        description=f"{name} test skill",
        storage_skill_id=name,
        storage_path=str(skill_dir),
    )


def _skill_dir(skill: SkillMetadata) -> Path:
    assert skill.storage_path is not None
    return Path(skill.storage_path)


def _finish_run() -> None:
    from myrm_agent_harness.backends.skills.usage_recorder import commit_skill_run_usage

    commit_skill_run_usage()


class TestSelectSkillRecordsUsage:
    """skill_select_tool notes the selection; the run's end writes one use to the Curator ledger (.stats.json)."""

    @pytest.mark.asyncio
    async def test_first_load_is_a_use_without_a_success(
        self, tmp_path: Path, usage_collector: SkillStatsCollector
    ) -> None:
        skill = _storage_skill(tmp_path, "demo_skill")

        with (
            patch("myrm_agent_harness.agent.skill_agent.context.get_loaded_skills", return_value=[]),
            patch(
                "myrm_agent_harness.agent.meta_tools.skills.select.skill_select_tool.get_skill_document",
                return_value="# demo_skill SOP\nStep 1",
            ),
            patch("myrm_agent_harness.agent.skill_agent.context.add_loaded_skill"),
        ):
            tool = create_select_skill_tool([skill], AsyncMock())
            await tool.ainvoke({"skill_names": ["demo_skill"], "reason": "testing usage"})

        _finish_run()
        stats = usage_collector.get_stats(_skill_dir(skill))
        assert (_skill_dir(skill) / ".stats.json").exists()
        assert stats.call_count == 1
        assert stats.observed_count == 0
        assert stats.last_used_at is not None


class TestSelectSkillReloadAndFailures:
    """Reloads, missing files and failed loads must not distort the ledger."""

    @pytest.mark.asyncio
    async def test_reload_does_not_increment_stats(self, tmp_path: Path, usage_collector: SkillStatsCollector) -> None:
        skill = _storage_skill(tmp_path, "reload_skill")

        with (
            patch("myrm_agent_harness.agent.skill_agent.context.get_loaded_skills", return_value=[]),
            patch(
                "myrm_agent_harness.agent.meta_tools.skills.select.skill_select_tool.get_skill_document",
                return_value="# reload_skill SOP",
            ),
            patch("myrm_agent_harness.agent.skill_agent.context.add_loaded_skill"),
        ):
            tool = create_select_skill_tool([skill], AsyncMock())
            await tool.ainvoke({"skill_names": ["reload_skill"], "reason": "first load"})

        with (
            patch("myrm_agent_harness.agent.skill_agent.context.get_loaded_skills", return_value=[skill]),
            patch(
                "myrm_agent_harness.agent.meta_tools.skills.select.skill_select_tool.get_skill_document",
            ) as mock_doc,
        ):
            tool = create_select_skill_tool([skill], AsyncMock())
            result = await tool.ainvoke({"skill_names": ["reload_skill"], "reason": "reload"})

        _finish_run()
        mock_doc.assert_not_called()
        assert "already loaded" in result
        assert usage_collector.get_stats(_skill_dir(skill)).call_count == 1

    @pytest.mark.asyncio
    async def test_auxiliary_file_read_is_a_use(self, tmp_path: Path, usage_collector: SkillStatsCollector) -> None:
        skill = _storage_skill(tmp_path, "file_skill")

        with (
            patch("myrm_agent_harness.agent.skill_agent.context.get_loaded_skills", return_value=[]),
            patch(
                "myrm_agent_harness.agent.meta_tools.skills.select.skill_select_tool.get_skill_file",
                return_value="print('hi')",
            ),
        ):
            tool = create_select_skill_tool([skill], AsyncMock())
            await tool.ainvoke({"skill_names": ["file_skill"], "reason": "read", "file_path": "scripts/run.py"})

        _finish_run()
        stats = usage_collector.get_stats(_skill_dir(skill))
        assert (stats.call_count, stats.observed_count) == (1, 0)

    @pytest.mark.asyncio
    async def test_missing_auxiliary_file_leaves_no_trace(
        self, tmp_path: Path, usage_collector: SkillStatsCollector
    ) -> None:
        skill = _storage_skill(tmp_path, "file_skill")

        with (
            patch("myrm_agent_harness.agent.skill_agent.context.get_loaded_skills", return_value=[]),
            patch(
                "myrm_agent_harness.agent.meta_tools.skills.select.skill_select_tool.get_skill_file",
                return_value=None,
            ),
        ):
            tool = create_select_skill_tool([skill], AsyncMock())
            await tool.ainvoke({"skill_names": ["file_skill"], "reason": "missing", "file_path": "scripts/gone.py"})

        _finish_run()
        assert usage_collector.get_stats(_skill_dir(skill)).call_count == 0

    @pytest.mark.asyncio
    async def test_failed_document_load_leaves_no_trace(
        self, tmp_path: Path, usage_collector: SkillStatsCollector
    ) -> None:
        skill = _storage_skill(tmp_path, "bad_doc_skill")

        with (
            patch("myrm_agent_harness.agent.skill_agent.context.get_loaded_skills", return_value=[]),
            patch(
                "myrm_agent_harness.agent.meta_tools.skills.select.skill_select_tool.get_skill_document",
                return_value="",
            ),
        ):
            tool = create_select_skill_tool([skill], AsyncMock())
            await tool.ainvoke({"skill_names": ["bad_doc_skill"], "reason": "bad doc"})

        _finish_run()
        assert usage_collector.get_stats(_skill_dir(skill)).call_count == 0
