"""Tests for MCPFileSystemStrategy (virtual /mcp/ path read strategy).

Covers read_file / write_file / is_directory / list_directory / exists / get_file_size /
_read_mcp_function_doc across MCP-skill and non-MCP-skill paths.
"""

from __future__ import annotations

import pytest

from myrm_agent_harness.agent.meta_tools.file_ops.strategies.mcp_strategy import (
    MCPFileSystemStrategy,
)
from myrm_agent_harness.backends.skills.types import MCPSkillData, SkillMetadata


def _mcp_skill_meta(name: str = "mcp_12306_mcp_skill") -> SkillMetadata:
    """MCP skill metadata with one function doc generation path."""
    mcp = MCPSkillData(
        server="12306-mcp",
        tools=["get-tickets"],
        config=[],
        tool_schemas={
            "get-tickets": {
                "description": "Query train tickets by date and route",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "date": {
                            "type": "string",
                            "description": "Departure date",
                            "format": "date",
                        }
                    },
                    "required": ["date"],
                },
            }
        },
    )
    return SkillMetadata(name=name, description="Train tickets", mcp=mcp)


@pytest.fixture
def strategy() -> MCPFileSystemStrategy:
    return MCPFileSystemStrategy([_mcp_skill_meta()])


@pytest.fixture
def local_strategy() -> MCPFileSystemStrategy:
    return MCPFileSystemStrategy([SkillMetadata(name="local_skill", description="Local")])


class TestReadAndExists:
    async def test_read_file_returns_doc_lines(self, strategy) -> None:
        lines = await strategy.read_file("/mcp/mcp_12306_mcp_skill/get-tickets.md")
        assert isinstance(lines, list)
        assert any("Query train tickets" in line for line in lines)

    async def test_read_file_does_not_repeat_call_rules(self, strategy) -> None:
        """Import/Returns already live in the doc template, so the read must not append them again."""
        lines = await strategy.read_file("/mcp/mcp_12306_mcp_skill/get-tickets.md")
        joined = "\n".join(lines)
        assert "MCP Function Call Rules" not in joined
        assert "get_tickets" in joined

    async def test_get_file_size_positive(self, strategy) -> None:
        size = await strategy.get_file_size("/mcp/mcp_12306_mcp_skill/get-tickets.md")
        assert isinstance(size, int)
        assert size > 0

    async def test_exists_directory(self, strategy) -> None:
        assert await strategy.exists("/mcp/mcp_12306_mcp_skill") is True

    async def test_exists_file(self, strategy) -> None:
        assert await strategy.exists("/mcp/mcp_12306_mcp_skill/get-tickets.md") is True

    async def test_exists_unknown_skill_false(self, strategy) -> None:
        assert await strategy.exists("/mcp/unknown_skill") is False

    async def test_exists_unknown_function_false(self, strategy) -> None:
        assert await strategy.exists("/mcp/mcp_12306_mcp_skill/missing.md") is False


class TestIsDirectory:
    async def test_skill_dir(self, strategy) -> None:
        assert await strategy.is_directory("/mcp/mcp_12306_mcp_skill") is True

    async def test_function_file_not_dir(self, strategy) -> None:
        assert await strategy.is_directory("/mcp/mcp_12306_mcp_skill/get-tickets.md") is False

    async def test_unknown_skill_not_dir(self, strategy) -> None:
        assert await strategy.is_directory("/mcp/unknown_skill") is False

    async def test_non_mcp_skill_not_dir(self, local_strategy) -> None:
        assert await local_strategy.is_directory("/mcp/local_skill") is False


class TestListDirectory:
    async def test_lists_function_docs(self, strategy) -> None:
        entries = await strategy.list_directory("/mcp/mcp_12306_mcp_skill")
        assert len(entries) == 1
        assert entries[0][0] == "get_tickets.md"
        assert entries[0][1] is False
        assert entries[0][2] == 1024

    async def test_invalid_path_raises(self, strategy) -> None:
        with pytest.raises(NotADirectoryError):
            await strategy.list_directory("/mcp/a/b/c")

    async def test_unknown_skill_raises(self, strategy) -> None:
        with pytest.raises(FileNotFoundError):
            await strategy.list_directory("/mcp/unknown_skill")

    async def test_non_mcp_skill_raises(self, local_strategy) -> None:
        with pytest.raises(ValueError, match="not an MCP skill"):
            await local_strategy.list_directory("/mcp/local_skill")


class TestWriteDenied:
    async def test_write_file_denied(self, strategy) -> None:
        with pytest.raises(PermissionError):
            await strategy.write_file("/mcp/x/y.md", "content")


class TestReadDocErrors:
    async def test_invalid_path_format_raises(self, strategy) -> None:
        with pytest.raises(ValueError, match="Invalid MCP path"):
            strategy._read_mcp_function_doc("/mcp/only_two_parts")

    async def test_unknown_skill_raises(self, strategy) -> None:
        with pytest.raises(FileNotFoundError, match="Skill not found"):
            strategy._read_mcp_function_doc("/mcp/unknown_skill/get-tickets.md")

    async def test_non_mcp_skill_raises(self, local_strategy) -> None:
        with pytest.raises(ValueError, match="not an MCP skill"):
            local_strategy._read_mcp_function_doc("/mcp/local_skill/whatever.md")

    async def test_unknown_function_raises(self, strategy) -> None:
        with pytest.raises(FileNotFoundError, match="not found"):
            strategy._read_mcp_function_doc("/mcp/mcp_12306_mcp_skill/missing.md")


class TestMissingPathMessage:
    """A doc path that does not exist says what is wrong and what exists, not a bare "absent"."""

    async def test_skill_name_without_its_prefix_lists_the_real_skill(self, strategy) -> None:
        message = await strategy.missing_path_message("/mcp/12306_mcp_skill/get-tickets.md")
        assert "Skill not found: 12306_mcp_skill" in message
        assert "mcp_12306_mcp_skill" in message

    async def test_skill_directory_path_lists_the_real_skill(self, strategy) -> None:
        message = await strategy.missing_path_message("/mcp/12306")
        assert "Skill not found: 12306" in message
        assert "mcp_12306_mcp_skill" in message

    async def test_a_skill_that_is_not_an_mcp_skill_is_named_as_such(self, local_strategy) -> None:
        message = await local_strategy.missing_path_message("/mcp/local_skill")
        assert message == "'local_skill' is not an MCP skill"

    async def test_only_mcp_skills_are_offered(self) -> None:
        mixed = MCPFileSystemStrategy([_mcp_skill_meta(), SkillMetadata(name="local_skill", description="Local")])
        message = await mixed.missing_path_message("/mcp/nope/x.md")
        assert "mcp_12306_mcp_skill" in message
        assert "local_skill" not in message

    async def test_misspelled_function_lists_the_closest_names(self, strategy) -> None:
        message = await strategy.missing_path_message("/mcp/mcp_12306_mcp_skill/get-ticket.md")
        assert "Function 'get-ticket' not found in skill 'mcp_12306_mcp_skill'" in message
        assert "Closest names: get_tickets" in message

    async def test_an_existing_doc_keeps_the_plain_message(self, strategy) -> None:
        path = "/mcp/mcp_12306_mcp_skill/get-tickets.md"
        assert await strategy.missing_path_message(path) == f"Path not found: {path}"

    async def test_view_validation_raises_the_strategy_message(self, strategy) -> None:
        from myrm_agent_harness.agent.meta_tools.file_ops.core.operation_context import (
            OperationContext,
            OperationType,
        )
        from myrm_agent_harness.agent.meta_tools.file_ops.validators.permission_validator import (
            PermissionValidator,
        )

        context = OperationContext(operation=OperationType.VIEW, executor=None, paths=["/mcp/12306_mcp_skill/x.md"])
        with pytest.raises(FileNotFoundError, match="Skill not found: 12306_mcp_skill") as raised:
            await PermissionValidator(strategy).validate(context, "/mcp/12306_mcp_skill/x.md")
        assert "mcp_12306_mcp_skill" in str(raised.value)


class TestDocTemplateOwnsCallContract:
    def test_doc_template_names_observation(self) -> None:
        """L3 must still tell the model how to inspect an undocumented return shape."""
        from myrm_agent_harness.agent.skills.mcp.schema_returns import build_returns_section

        fallback = build_returns_section(None)
        assert "[OBSERVATION]" in fallback
        assert "json.loads()" in fallback
