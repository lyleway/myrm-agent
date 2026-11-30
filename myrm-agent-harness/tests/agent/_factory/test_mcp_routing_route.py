"""Unit tests for route_mcp_servers and PTC skill generation wiring."""

from __future__ import annotations

import logging
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from myrm_agent_harness.agent._factory.mcp_routing import (
    MCPRoutingResult,
    demote_direct_servers_over_budget,
    estimate_schema_tokens,
    estimate_single_tool_tokens,
    route_mcp_servers,
)
from myrm_agent_harness.agent._factory.mcp_surface import MCPSurfaceMode
from myrm_agent_harness.backends.skills.types import MCPSkillData, SkillMetadata
from myrm_agent_harness.toolkits.mcp.config import MCPConfig


@pytest.fixture(autouse=True)
def _stable_direct_threshold(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep routing tests deterministic across token-estimation changes."""
    monkeypatch.setattr(
        "myrm_agent_harness.agent._factory.mcp_routing.compute_direct_threshold",
        lambda *args, **kwargs: 100,
    )


def _make_mock_tool(name: str, schema_size: int = 50, *, param_props: int = 1) -> MagicMock:
    tool = MagicMock()
    tool.name = name
    tool.description = f"Tool {name}"
    properties = {f"field_{i}": {"type": "string", "description": "x" * schema_size} for i in range(param_props)}
    mock_schema = MagicMock()
    mock_schema.model_json_schema.return_value = {
        "type": "object",
        "properties": properties,
    }
    tool.get_input_schema = MagicMock(return_value=mock_schema)
    tool.args_schema = mock_schema.model_json_schema.return_value
    return tool


def _mock_connection(tools_by_server: dict[str, list[MagicMock]]) -> MagicMock:
    conn = MagicMock()
    conn.tools_by_server = tools_by_server
    return conn


@pytest.mark.asyncio
async def test_route_mcp_servers_direct_path() -> None:
    cfg = MCPConfig(name="small", type="stdio", command="echo")
    tools = [_make_mock_tool(f"tool_{i}", schema_size=20) for i in range(2)]
    manager = MagicMock()
    manager.get_connection = AsyncMock(return_value=_mock_connection({"small": tools}))

    with patch(
        "myrm_agent_harness.toolkits.mcp.connection_manager.get_mcp_connection_manager",
        AsyncMock(return_value=manager),
    ):
        result = await route_mcp_servers([cfg])

    assert isinstance(result, MCPRoutingResult)
    assert len(result.direct_tools) == 2
    assert result.skills == []


@pytest.mark.asyncio
async def test_route_mcp_servers_ptc_path() -> None:
    cfg = MCPConfig(name="large", type="stdio", command="echo")
    tools = [_make_mock_tool(f"tool_{i}", schema_size=500, param_props=5) for i in range(100)]
    manager = MagicMock()
    manager.get_connection = AsyncMock(return_value=_mock_connection({"large": tools}))

    skill_meta = SkillMetadata(
        name="mcp_large_skill",
        description="Large MCP",
        mcp=MCPSkillData(
            server="large",
            tools=["tool_0"],
            config=[{"name": "large", "type": "stdio", "command": "echo"}],
        ),
    )

    with (
        patch(
            "myrm_agent_harness.toolkits.mcp.connection_manager.get_mcp_connection_manager",
            AsyncMock(return_value=manager),
        ),
        patch(
            "myrm_agent_harness.agent.skills.mcp.core_generator.mcp_skill_generator.generate_metadata_only",
            AsyncMock(return_value=[skill_meta]),
        ),
    ):
        result = await route_mcp_servers([cfg])

    assert result.direct_tools == []
    assert result.skills == [skill_meta]


@pytest.mark.asyncio
async def test_route_mcp_servers_skips_failed_connection() -> None:
    cfg = MCPConfig(name="broken", type="stdio", command="echo")
    manager = MagicMock()
    manager.get_connection = AsyncMock(side_effect=RuntimeError("connection refused"))

    with patch(
        "myrm_agent_harness.toolkits.mcp.connection_manager.get_mcp_connection_manager",
        AsyncMock(return_value=manager),
    ):
        result = await route_mcp_servers([cfg])

    assert result.direct_tools == []
    assert result.skills == []


@pytest.mark.asyncio
async def test_route_mcp_servers_skips_empty_tools() -> None:
    cfg = MCPConfig(name="empty", type="stdio", command="echo")
    manager = MagicMock()
    manager.get_connection = AsyncMock(return_value=_mock_connection({"empty": []}))

    with patch(
        "myrm_agent_harness.toolkits.mcp.connection_manager.get_mcp_connection_manager",
        AsyncMock(return_value=manager),
    ):
        result = await route_mcp_servers([cfg])

    assert result.direct_tools == []
    assert result.skills == []


@pytest.mark.asyncio
async def test_route_mcp_servers_aggregate_demotion() -> None:
    """Multiple small servers can demote largest when aggregate budget exceeded."""
    cfg_a = MCPConfig(name="server_a", type="stdio", command="echo")
    cfg_b = MCPConfig(name="server_b", type="stdio", command="echo")
    tools_a = [_make_mock_tool(f"a_{i}", schema_size=400, param_props=4) for i in range(3)]
    tools_b = [_make_mock_tool(f"b_{i}", schema_size=400, param_props=4) for i in range(3)]

    async def get_connection(_configs: list[MCPConfig]) -> MagicMock:
        name = _configs[0].name
        if name == "server_a":
            return _mock_connection({"server_a": tools_a})
        return _mock_connection({"server_b": tools_b})

    manager = MagicMock()
    manager.get_connection = get_connection

    skill_meta = SkillMetadata(
        name="mcp_demoted_skill",
        description="Demoted",
        mcp=MCPSkillData(
            server="server_a",
            tools=["a_0"],
            config=[{"name": "server_a", "type": "stdio", "command": "echo"}],
        ),
    )

    with (
        patch(
            "myrm_agent_harness.agent._factory.mcp_routing.compute_direct_threshold",
            return_value=10000,
        ),
        patch(
            "myrm_agent_harness.agent._factory.mcp_routing.estimate_schema_tokens",
            return_value=1000,
        ),
        patch(
            "myrm_agent_harness.agent._factory.mcp_routing.demote_direct_servers_over_budget",
            lambda bundles: demote_direct_servers_over_budget(bundles, budget=1500),
        ),
        patch(
            "myrm_agent_harness.toolkits.mcp.connection_manager.get_mcp_connection_manager",
            AsyncMock(return_value=manager),
        ),
        patch(
            "myrm_agent_harness.agent.skills.mcp.core_generator.mcp_skill_generator.generate_metadata_only",
            AsyncMock(return_value=[skill_meta]),
        ),
    ):
        result = await route_mcp_servers(
            [cfg_a, cfg_b],
            surface_mode=MCPSurfaceMode.AUTO,
        )

    assert len(result.direct_tools) > 0
    assert len(result.skills) == 1


@pytest.mark.asyncio
async def test_route_mcp_servers_aggregate_over_budget_demotes_to_ptc() -> None:
    """Aggregate direct schema over budget demotes largest server to PTC."""
    cfg_a = MCPConfig(name="server_a", type="stdio", command="echo")
    cfg_b = MCPConfig(name="server_b", type="stdio", command="echo")
    tools_a = [_make_mock_tool(f"a_{i}", schema_size=250, param_props=3) for i in range(8)]
    tools_b = [_make_mock_tool(f"b_{i}", schema_size=250, param_props=3) for i in range(8)]

    async def get_connection(cfgs: list[MCPConfig]) -> MagicMock:
        name = cfgs[0].name
        conn_tools = {"server_a": tools_a, "server_b": tools_b}
        return _mock_connection({name: conn_tools[name]})

    manager = MagicMock()
    manager.get_connection = get_connection

    skill_meta = SkillMetadata(
        name="mcp_server_a_skill",
        description="Demoted server",
        mcp=MCPSkillData(
            server="server_a",
            tools=["a_0"],
            config=[{"name": "server_a", "type": "stdio", "command": "echo"}],
        ),
    )

    with (
        patch(
            "myrm_agent_harness.agent._factory.mcp_routing.compute_direct_threshold",
            return_value=10000,
        ),
        patch(
            "myrm_agent_harness.agent._factory.mcp_routing.estimate_schema_tokens",
            return_value=1000,
        ),
        patch(
            "myrm_agent_harness.agent._factory.mcp_routing.demote_direct_servers_over_budget",
            lambda bundles: demote_direct_servers_over_budget(bundles, budget=1500),
        ),
        patch(
            "myrm_agent_harness.toolkits.mcp.connection_manager.get_mcp_connection_manager",
            AsyncMock(return_value=manager),
        ),
        patch(
            "myrm_agent_harness.agent.skills.mcp.core_generator.mcp_skill_generator.generate_metadata_only",
            AsyncMock(return_value=[skill_meta]),
        ),
    ):
        result = await route_mcp_servers(
            [cfg_a, cfg_b],
            surface_mode=MCPSurfaceMode.AUTO,
        )

    assert len(result.direct_tools) > 0
    assert len(result.skills) == 1


@pytest.mark.asyncio
async def test_route_mcp_servers_direct_fc_overrides_per_server_threshold(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """DIRECT_FC mode forces all servers into direct path, even above per-server threshold."""
    cfg = MCPConfig(name="large", type="stdio", command="echo")
    tools = [_make_mock_tool(f"tool_{i}", schema_size=500) for i in range(30)]
    threshold = 100
    assert estimate_schema_tokens(tools) > threshold, "precondition: the server must exceed the direct threshold"
    manager = MagicMock()
    manager.get_connection = AsyncMock(return_value=_mock_connection({"large": tools}))

    with (
        patch("myrm_agent_harness.agent._factory.mcp_routing.compute_direct_threshold", return_value=threshold),
        patch(
            "myrm_agent_harness.toolkits.mcp.connection_manager.get_mcp_connection_manager",
            AsyncMock(return_value=manager),
        ),
        caplog.at_level(logging.INFO, logger="myrm_agent_harness.agent._factory.mcp_routing"),
    ):
        result = await route_mcp_servers([cfg], surface_mode=MCPSurfaceMode.DIRECT_FC)

    assert len(result.direct_tools) == 30
    assert result.skills == []
    assert "forced direct" in caplog.text


@pytest.mark.asyncio
async def test_route_mcp_servers_auto_mode_unaffected_by_direct_fc_fix() -> None:
    """AUTO mode still routes large servers to PTC (regression guard)."""
    cfg = MCPConfig(name="large", type="stdio", command="echo")
    tools = [_make_mock_tool(f"tool_{i}", schema_size=500, param_props=5) for i in range(100)]
    manager = MagicMock()
    manager.get_connection = AsyncMock(return_value=_mock_connection({"large": tools}))

    skill_meta = SkillMetadata(
        name="mcp_large_skill",
        description="Large MCP",
        mcp=MCPSkillData(
            server="large",
            tools=["tool_0"],
            config=[{"name": "large", "type": "stdio", "command": "echo"}],
        ),
    )

    with (
        patch(
            "myrm_agent_harness.toolkits.mcp.connection_manager.get_mcp_connection_manager",
            AsyncMock(return_value=manager),
        ),
        patch(
            "myrm_agent_harness.agent.skills.mcp.core_generator.mcp_skill_generator.generate_metadata_only",
            AsyncMock(return_value=[skill_meta]),
        ),
    ):
        result = await route_mcp_servers([cfg], surface_mode=MCPSurfaceMode.AUTO)

    assert result.direct_tools == []
    assert len(result.skills) == 1


class TestEstimateSingleToolTokens:
    def test_returns_positive_for_valid_tool(self) -> None:
        tool = _make_mock_tool("single")
        assert estimate_single_tool_tokens(tool) > 0


@pytest.mark.asyncio
async def test_direct_tool_wrapper_uses_shared_result_cache() -> None:
    from myrm_agent_harness.agent._factory.mcp_routing import _wrap_direct_tool_with_cache
    from myrm_agent_harness.agent.skills.mcp.cache_policy import get_cache_buckets
    from myrm_agent_harness.core.context_vars import chat_id_var
    from myrm_agent_harness.toolkits.mcp.structured_tool import SafeStructuredTool

    calls = 0

    async def fetch(value: str) -> str:
        nonlocal calls
        calls += 1
        return f"result:{value}"

    tool = SafeStructuredTool(
        name="fetch",
        description="Fetch",
        args_schema={"type": "object", "properties": {"value": {"type": "string"}}, "required": ["value"]},
        coroutine=fetch,
        response_format="content",
        metadata={"readOnlyHint": True},
    )
    cfg = MCPConfig(name="server", type="stdio", command="echo", cache_ttl_seconds=60, cacheable_tools=["fetch"])
    get_cache_buckets().default.clear()
    token = chat_id_var.set("test-session")
    try:
        wrapped = _wrap_direct_tool_with_cache(tool, cfg)
        first = await wrapped.ainvoke({"value": "x"})
        second = await wrapped.ainvoke({"value": "x"})
    finally:
        chat_id_var.reset(token)

    assert first == second == "result:x"
    assert calls == 1
