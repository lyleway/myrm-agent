"""Tests that glob_tool/grep_tool stay eager when file_ops is enabled.

glob/grep must mount with file_read/write/edit via FileAccessMode.FULL at Turn1,
not via a separate deferred discovery pool.
"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from myrm_agent_harness.agent.meta_tools import get_meta_tools
from myrm_agent_harness.agent.meta_tools.discover_capability.discover_capability_tool import (
    sync_discover_capability_tool,
)
from myrm_agent_harness.agent.meta_tools.mount_policy import FileAccessMode
from myrm_agent_harness.agent.skills.runtime.catalog_summary import L1_CATALOG_MAX_TOKENS, estimate_skill_entry_tokens
from myrm_agent_harness.agent.tool_management.registry import ToolRegistry
from myrm_agent_harness.backends.skills.types import SkillMetadata


@pytest.fixture
def skill_backend() -> MagicMock:
    backend = MagicMock()
    backend.load_skill = MagicMock()
    return backend


class TestFileSearchEager:
    def test_glob_grep_in_resolved_tools_when_file_ops_enabled(
        self,
        skill_backend: MagicMock,
    ) -> None:
        registry = ToolRegistry()
        tools = get_meta_tools(
            [],
            skill_backend,
            registry=registry,
            file_access_mode=FileAccessMode.FULL,
            enable_shell_tools=False,
        )

        returned_names = {t.name for t in tools}
        assert {"glob_tool", "grep_tool"}.issubset(returned_names)
        assert {"file_read_tool", "file_write_tool", "file_edit_tool"}.issubset(returned_names)

    def test_glob_grep_not_runtime_only_registry(
        self,
        skill_backend: MagicMock,
    ) -> None:
        registry = ToolRegistry()
        get_meta_tools(
            [],
            skill_backend,
            registry=registry,
            file_access_mode=FileAccessMode.FULL,
            enable_shell_tools=False,
        )

        runtime_names = {t.name for t in registry.get_runtime_tools()}
        assert "glob_tool" not in runtime_names
        assert "grep_tool" not in runtime_names

    def test_glob_grep_absent_when_file_ops_disabled(
        self,
        skill_backend: MagicMock,
    ) -> None:
        registry = ToolRegistry()
        tools = get_meta_tools(
            [],
            skill_backend,
            registry=registry,
            file_access_mode=FileAccessMode.NONE,
            enable_shell_tools=False,
        )

        returned_names = {t.name for t in tools}
        assert "glob_tool" not in returned_names
        assert "grep_tool" not in returned_names

    def test_discover_does_not_list_glob_grep_as_deferred_native(
        self,
        skill_backend: MagicMock,
    ) -> None:
        sample_skill = SkillMetadata(
            name="demo_skill",
            description="Demo skill for testing",
            model_invocable=True,
            available=True,
        )
        many_skills = [
            SkillMetadata(
                name=f"bound_skill_{index:02d}",
                description=f"desc {index} " + "detailed capability description " * 40,
                model_invocable=True,
                available=True,
            )
            for index in range(21)
        ]
        many_skills[0] = sample_skill
        assert sum(estimate_skill_entry_tokens(skill) for skill in many_skills) > L1_CATALOG_MAX_TOKENS
        registry = ToolRegistry()
        get_meta_tools(
            many_skills,
            skill_backend,
            registry=registry,
            file_access_mode=FileAccessMode.FULL,
            enable_shell_tools=False,
        )
        sync_discover_capability_tool(registry, skills=many_skills)
        discover = next(t for t in registry.resolve() if t.name == "skill_search_tool")
        description = discover.description or ""
        assert "glob_tool" not in description
        assert "grep_tool" not in description
        assert "skill_analyze_tool" not in description

    def test_bash_process_tools_eager_when_bash_enabled(
        self,
        skill_backend: MagicMock,
    ) -> None:
        registry = ToolRegistry()
        tools = get_meta_tools(
            [],
            skill_backend,
            registry=registry,
            file_access_mode=FileAccessMode.NONE,
            enable_shell_tools=True,
        )

        returned_names = {t.name for t in tools}
        assert "bash_code_execute_tool" in returned_names
        assert "bash_process_tool" in returned_names

        runtime_only_names = {t.name for t in registry.get_runtime_tools()}
        assert "bash_process_tool" not in runtime_only_names
