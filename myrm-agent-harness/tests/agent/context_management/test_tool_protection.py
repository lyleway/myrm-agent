"""Tests for the tool protection sets: each name in them is a tool the agent can call, each stage reads its own set, and the default configuration protects the memory search tool."""

from __future__ import annotations

from collections.abc import Collection

import pytest
from langchain_core.messages import ToolMessage

from myrm_agent_harness.agent.context_management.infra.schemas import ToolProtectionConfig
from myrm_agent_harness.agent.context_management.infra.schemas.tool_protection import (
    BUILTIN_ACTIVE_PRUNE_NEVER_TOOLS,
    BUILTIN_FILTER_PROTECTED_TOOLS,
    BUILTIN_TTL_PROTECTED_TOOLS,
    DEFAULT_BUSINESS_PROTECTED_TOOLS,
    DEFAULT_SOFT_ONLY_TOOLS,
)
from myrm_agent_harness.agent.context_management.pipeline.base import ProcessorContext
from myrm_agent_harness.agent.context_management.pipeline.processors.filter_processor import FilterProcessor
from myrm_agent_harness.agent.tool_management.tool_layers import is_registered_action_tool

PROTECTION_SETS: dict[str, Collection[str]] = {
    "BUILTIN_FILTER_PROTECTED_TOOLS": BUILTIN_FILTER_PROTECTED_TOOLS,
    "BUILTIN_TTL_PROTECTED_TOOLS": BUILTIN_TTL_PROTECTED_TOOLS,
    "BUILTIN_ACTIVE_PRUNE_NEVER_TOOLS": BUILTIN_ACTIVE_PRUNE_NEVER_TOOLS,
    "DEFAULT_BUSINESS_PROTECTED_TOOLS": DEFAULT_BUSINESS_PROTECTED_TOOLS,
    "DEFAULT_SOFT_ONLY_TOOLS": DEFAULT_SOFT_ONLY_TOOLS,
}

MEMORY_SEARCH_TOOL = "memory_search_tool"
WEB_TOOLS = ("web_search_tool", "web_fetch_tool")


@pytest.mark.parametrize("set_name", sorted(PROTECTION_SETS))
def test_every_name_in_a_protection_set_is_a_registered_tool(set_name: str) -> None:
    """The check is by exact name, so a name no tool carries protects nothing and nothing reports it."""
    unregistered = sorted(name for name in PROTECTION_SETS[set_name] if not is_registered_action_tool(name))

    assert unregistered == []


def test_the_default_configuration_protects_the_memory_search_tool_on_every_prune_path() -> None:
    config = ToolProtectionConfig.default()

    assert config.is_filter_protected(MEMORY_SEARCH_TOOL)
    assert config.is_ttl_protected(MEMORY_SEARCH_TOOL)
    assert config.is_active_prune_never(MEMORY_SEARCH_TOOL)
    assert config.prune_mode(MEMORY_SEARCH_TOOL) == "protect"


@pytest.mark.parametrize("tool", WEB_TOOLS)
def test_web_tools_skip_the_filter_but_stay_prunable(tool: str) -> None:
    """The filter exemption is its own set: the cache-TTL and active prunes still archive an old web result."""
    config = ToolProtectionConfig.default()

    assert config.is_filter_protected(tool)
    assert not config.is_ttl_protected(tool)
    assert not config.is_active_prune_never(tool)
    assert config.prune_mode(tool) == "allow"


@pytest.mark.parametrize(
    ("tool", "active_prune_never"),
    [("skill_select_tool", True), ("todo_write", True), ("file_read_tool", False)],
)
def test_the_original_protected_tools_keep_their_protection(tool: str, active_prune_never: bool) -> None:
    config = ToolProtectionConfig.default()

    assert config.is_filter_protected(tool)
    assert config.is_ttl_protected(tool)
    assert config.is_active_prune_never(tool) is active_prune_never
    assert config.prune_mode(tool) == "protect"


def test_a_business_protected_tool_is_protected_in_every_stage() -> None:
    config = ToolProtectionConfig(business_protected={"custom_tool"})

    assert config.is_filter_protected("custom_tool")
    assert config.is_ttl_protected("custom_tool")
    assert config.is_active_prune_never("custom_tool")
    assert config.prune_mode("custom_tool") == "protect"


def test_a_soft_only_tool_has_its_own_prune_mode_and_is_not_filter_protected() -> None:
    config = ToolProtectionConfig(business_protected=set(), soft_only_tools={"recall_tool"})

    assert config.prune_mode("recall_tool") == "soft_only"
    assert not config.is_filter_protected("recall_tool")


@pytest.mark.parametrize("tool", ["file_read_tool", *WEB_TOOLS, MEMORY_SEARCH_TOOL])
def test_a_disabled_configuration_protects_nothing(tool: str) -> None:
    config = ToolProtectionConfig.disabled()

    assert not config.is_filter_protected(tool)
    assert not config.is_ttl_protected(tool)
    assert not config.is_active_prune_never(tool)
    assert config.prune_mode(tool) == "allow"


@pytest.mark.asyncio
async def test_a_large_memory_search_result_is_not_filtered() -> None:
    result_text = "memory " * 25_000
    context = ProcessorContext(
        messages=[ToolMessage(content=result_text, tool_call_id="call-1", name=MEMORY_SEARCH_TOOL)],
        user_query="test",
        llm=None,
    )

    result = await FilterProcessor().process(context)

    assert result.messages[0].content == result_text
    assert any("protected_tools" in operation for operation in result.operations)
