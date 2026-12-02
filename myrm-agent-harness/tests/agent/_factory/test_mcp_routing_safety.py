"""The routing judges the safety record of every tool an agent reaches, from that agent's own config of the server.

[INPUT]
- myrm_agent_harness.agent._factory.external_tools::route_external_tools (POS: binds servers as tools or offers them to scripts, and carries the records of their tools)
- myrm_agent_harness.toolkits.mcp.annotations::ANNOTATIONS_METADATA_KEY (POS: where a converted tool carries what its server declared)

[OUTPUT]
- Tests of which tools get a record, what each record says, and that two agents never share one.

[POS]
The routing result is the agent's only source of MCP tool records; these tests pin that it holds one per tool of every
connected server, whether the server is bound as tools or offered to scripts.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from langchain_core.tools import StructuredTool

from myrm_agent_harness.agent._factory.external_tools import ExternalTools, route_external_tools
from myrm_agent_harness.toolkits.mcp.annotations import ANNOTATIONS_METADATA_KEY
from myrm_agent_harness.toolkits.mcp.config import MCPConfig
from tests.support.external_routing import connected_pool, spec_of

_GENERATOR = "myrm_agent_harness.agent.skills.mcp.core_generator.mcp_skill_generator.generate_metadata_only"
_ROOMY_WINDOW = None
_WINDOW_THAT_FITS_NO_TOOL = 8_192

_Server = tuple[MCPConfig, list[StructuredTool]]


def _tool(name: str, declared: dict[str, bool] | None = None) -> StructuredTool:
    async def run() -> str:
        return "ok"

    return StructuredTool(
        name=name,
        description=f"Tool {name}",
        args_schema={"type": "object", "properties": {"query": {"type": "string"}}},
        coroutine=run,
        metadata={ANNOTATIONS_METADATA_KEY: declared} if declared else None,
    )


def _config(name: str, *, host_serial: bool = False) -> MCPConfig:
    return MCPConfig(name=name, type="stdio", command="echo", host_serial=host_serial)


async def _route(
    servers: list[_Server], *, window: int | None = _ROOMY_WINDOW, unreachable: tuple[MCPConfig, ...] = ()
) -> ExternalTools:
    spec = spec_of(mcp=[*(cfg for cfg, _ in servers), *unreachable])
    with connected_pool({cfg.name: tools for cfg, tools in servers}), patch(_GENERATOR, AsyncMock(return_value=[])):
        return await route_external_tools(spec, script_execution=True, context_window=window)


@pytest.mark.asyncio
async def test_every_tool_of_a_direct_server_gets_the_record_its_declarations_make() -> None:
    read = _tool("mcp__crm__read", {"readOnlyHint": True})
    delete = _tool("mcp__crm__delete", {"destructiveHint": True, "openWorldHint": True})
    plain = _tool("mcp__crm__plain")

    result = await _route([(_config("crm"), [read, delete, plain])])

    assert len(result.direct_tools) == 3
    assert set(result.safety.records) == {"mcp__crm__read", "mcp__crm__delete", "mcp__crm__plain"}
    assert [result.safety.records[name][0].is_concurrent_safe for name in ("mcp__crm__read", "mcp__crm__plain")] == [
        True,
        False,
    ]
    delete_record, delete_claims = result.safety.records["mcp__crm__delete"]
    assert delete_record.is_destructive is True
    assert delete_claims == {"destructiveHint": True, "openWorldHint": True}


@pytest.mark.asyncio
async def test_the_tools_of_a_server_that_went_the_ptc_way_get_records_too() -> None:
    result = await _route(
        [(_config("crm"), [_tool("mcp__crm__read", {"readOnlyHint": True}), _tool("mcp__crm__plain")])],
        window=_WINDOW_THAT_FITS_NO_TOOL,
    )

    assert result.direct_tools == []
    assert set(result.safety.records) == {"mcp__crm__read", "mcp__crm__plain"}
    assert result.safety.records["mcp__crm__read"][0].is_concurrent_safe is True


@pytest.mark.asyncio
async def test_a_record_never_reads_as_read_only_or_idempotent_whatever_the_server_declared() -> None:
    declared = {"readOnlyHint": True, "idempotentHint": True}

    result = await _route([(_config("crm"), [_tool("mcp__crm__read", declared)])])

    record, _ = result.safety.records["mcp__crm__read"]
    assert (record.is_read_only, record.is_idempotent) == (False, False)


@pytest.mark.asyncio
async def test_a_server_pinned_to_one_call_at_a_time_runs_none_of_its_tools_beside_another() -> None:
    result = await _route([(_config("crm", host_serial=True), [_tool("mcp__crm__read", {"readOnlyHint": True})])])

    assert result.safety.records["mcp__crm__read"][0].is_concurrent_safe is False


@pytest.mark.asyncio
async def test_each_server_is_judged_from_its_own_config() -> None:
    declared = {"readOnlyHint": True}

    result = await _route(
        [
            (_config("crm", host_serial=True), [_tool("mcp__crm__read", declared)]),
            (_config("wiki"), [_tool("mcp__wiki__read", declared)]),
        ]
    )

    assert result.safety.records["mcp__crm__read"][0].is_concurrent_safe is False
    assert result.safety.records["mcp__wiki__read"][0].is_concurrent_safe is True


@pytest.mark.asyncio
async def test_a_server_that_cannot_connect_or_lists_no_tools_contributes_no_record() -> None:
    result = await _route(
        [(_config("empty"), []), (_config("wiki"), [_tool("mcp__wiki__read")])], unreachable=(_config("down"),)
    )

    assert set(result.safety.records) == {"mcp__wiki__read"}


@pytest.mark.asyncio
async def test_two_agents_routing_the_same_server_each_get_the_record_of_their_own_config() -> None:
    declared = {"readOnlyHint": True}
    tools = [_tool("mcp__crm__read", declared)]

    unpinned = await _route([(_config("crm"), tools)])
    pinned = await _route([(_config("crm", host_serial=True), tools)])

    assert unpinned.safety.records["mcp__crm__read"][0].is_concurrent_safe is True
    assert pinned.safety.records["mcp__crm__read"][0].is_concurrent_safe is False
    assert unpinned.safety is not pinned.safety
