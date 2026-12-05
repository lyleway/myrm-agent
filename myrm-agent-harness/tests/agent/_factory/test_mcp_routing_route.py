"""The MCP half of external routing: servers are connected and measured, bound as tools or offered to scripts."""

from __future__ import annotations

import asyncio
import math
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from langchain_core.tools import BaseTool, StructuredTool

from myrm_agent_harness.agent._factory.direct_budget import AGGREGATE_DIRECT_TOKEN_BUDGET
from myrm_agent_harness.agent._factory.external_tools import route_external_tools
from myrm_agent_harness.agent._factory.mcp_routing import (
    _wrap_direct_tool_with_cache,
    direct_mcp_tools,
    discover_mcp_servers,
    mcp_script_skills,
)
from myrm_agent_harness.backends.skills.types import MCPSkillData, SkillMetadata
from myrm_agent_harness.toolkits.mcp.config import MCPConfig, mcp_config_to_runtime_dict
from myrm_agent_harness.utils.token_estimation import estimate_tools_schema_tokens
from tests.support.external_routing import connected_pool, mcp_server, spec_of

_GENERATOR = "myrm_agent_harness.agent.skills.mcp.core_generator.mcp_skill_generator.generate_metadata_only"
_MANAGER = "myrm_agent_harness.toolkits.mcp.connection_manager.get_mcp_connection_manager"


def _config(name: str) -> MCPConfig:
    return MCPConfig(name=name, type="stdio", command="echo")


def _tool(name: str, *, description_size: int = 50, properties: int = 1) -> BaseTool:
    """A real tool: the estimator reads a ``BaseTool``'s own fields, a bare mock reads as an empty schema."""
    schema: dict[str, object] = {
        "type": "object",
        "properties": {
            f"field_{n}": {"type": "string", "description": "x" * description_size} for n in range(properties)
        },
    }

    def run(**_: str) -> str:
        return ""

    return StructuredTool(name=name, description=f"Tool {name}", args_schema=schema, func=run)


def _skill(server: str) -> SkillMetadata:
    return SkillMetadata(
        name=f"mcp_{server}_skill",
        description=f"MCP {server}",
        mcp=MCPSkillData(server=server, tools=[f"mcp__{server}__read"], config=[]),
    )


def _skills_for_every_config(configs: list[MCPConfig]) -> list[SkillMetadata]:
    return [_skill(config.name) for config in configs]


class TestDiscovery:
    async def test_a_server_is_measured_by_what_its_tools_cost_on_the_wire(self) -> None:
        tools = [_tool(f"tool_{n}", description_size=20) for n in range(2)]

        with connected_pool({"small": tools}):
            discovery = await discover_mcp_servers([_config("small")])

        (server,) = discovery.servers
        assert server.config.name == "small"
        assert server.tools == tuple(tools)
        assert server.schema_tokens == estimate_tools_schema_tokens(tools) > 0

    async def test_a_server_that_cannot_connect_is_skipped_and_the_others_stay(self) -> None:
        with connected_pool({"up": [_tool("tool")]}):
            discovery = await discover_mcp_servers([_config("down"), _config("up")])

        assert [server.config.name for server in discovery.servers] == ["up"]

    async def test_servers_are_connected_without_waiting_through_a_slow_failure_again(self) -> None:
        """Discovery runs on the caller's time, so every connection it asks for may be refused to a probe."""
        with connected_pool({"up": [_tool("tool")], "other": [_tool("tool")]}) as pool:
            await discover_mcp_servers([_config("up"), _config("other")])

        assert [call.kwargs for call in pool.get_connection.await_args_list] == [{"defer_slow_failures": True}] * 2

    async def test_a_server_that_lists_no_tools_is_skipped(self) -> None:
        with connected_pool({"empty": []}):
            discovery = await discover_mcp_servers([_config("empty")])

        assert discovery.servers == []
        assert discovery.safety.records == {}

    async def test_servers_are_connected_at_the_same_time(self) -> None:
        """Each connection waits for the other: a loop that connects one after the other never gets past the first."""
        both_connecting = asyncio.Barrier(2)

        async def get_connection(configs: list[MCPConfig], *, defer_slow_failures: bool) -> SimpleNamespace:
            await both_connecting.wait()
            return SimpleNamespace(tools_by_server={configs[0].name: [_tool(f"{configs[0].name}_tool")]})

        manager = MagicMock()
        manager.get_connection = get_connection

        with patch(_MANAGER, AsyncMock(return_value=manager)):
            discovery = await asyncio.wait_for(discover_mcp_servers([_config("a"), _config("b")]), timeout=10)

        assert [server.config.name for server in discovery.servers] == ["a", "b"]


class TestDirectTools:
    def test_the_tools_of_the_servers_come_back_in_the_order_of_the_servers(self) -> None:
        tools = direct_mcp_tools([mcp_server("a", 10), mcp_server("b", 10)])

        assert [tool.name for tool in tools] == ["mcp__a__read", "mcp__b__read"]

    def test_no_server_binds_no_tool(self) -> None:
        assert direct_mcp_tools([]) == []


class TestScriptSkills:
    async def test_no_server_generates_nothing(self) -> None:
        generator = AsyncMock(return_value=[])

        with patch(_GENERATOR, generator):
            assert await mcp_script_skills([]) == []

        generator.assert_not_called()

    async def test_a_skill_carries_the_config_of_its_own_server(self) -> None:
        servers = [mcp_server("a", 10), mcp_server("b", 10)]
        generator = AsyncMock(side_effect=_skills_for_every_config)

        with patch(_GENERATOR, generator):
            skills = await mcp_script_skills(servers)

        configs = {server.config.name: server.config for server in servers}
        for skill in skills:
            assert skill.mcp is not None
            assert skill.mcp.config == [mcp_config_to_runtime_dict(configs[skill.mcp.server])]

    async def test_a_skill_that_names_no_server_of_the_pool_carries_every_config(self) -> None:
        servers = [mcp_server("a", 10), mcp_server("b", 10)]

        with patch(_GENERATOR, AsyncMock(return_value=[_skill("elsewhere")])):
            (skill,) = await mcp_script_skills(servers)

        assert skill.mcp is not None
        assert skill.mcp.config == [mcp_config_to_runtime_dict(server.config) for server in servers]


class TestRoutingOverRealDiscovery:
    async def test_a_server_that_fits_the_pool_is_bound_directly(self) -> None:
        tools = [_tool(f"tool_{n}", description_size=20) for n in range(2)]

        with connected_pool({"small": tools}):
            routed = await route_external_tools(spec_of(mcp=["small"]), script_execution=True, context_window=None)

        assert [tool.name for tool in routed.direct_tools] == ["tool_0", "tool_1"]
        assert routed.skills == []

    async def test_a_server_over_the_pool_is_offered_to_scripts(self) -> None:
        tools = [_tool(f"tool_{n}", description_size=500, properties=5) for n in range(100)]
        assert estimate_tools_schema_tokens(tools) > AGGREGATE_DIRECT_TOKEN_BUDGET

        with connected_pool({"large": tools}), patch(_GENERATOR, AsyncMock(side_effect=_skills_for_every_config)):
            routed = await route_external_tools(spec_of(mcp=["large"]), script_execution=True, context_window=None)

        assert routed.direct_tools == []
        assert [skill.name for skill in routed.skills] == ["mcp_large_skill"]

    async def test_of_two_servers_that_cost_the_same_and_do_not_fit_together_the_first_goes_to_scripts(self) -> None:
        per_tool = estimate_tools_schema_tokens([_tool("probe", description_size=250, properties=3)])
        count = math.ceil(AGGREGATE_DIRECT_TOKEN_BUDGET * 0.6 / per_tool)
        tools_a = [_tool(f"a_{n}", description_size=250, properties=3) for n in range(count)]
        tools_b = [_tool(f"b_{n}", description_size=250, properties=3) for n in range(count)]
        assert estimate_tools_schema_tokens(tools_a) <= AGGREGATE_DIRECT_TOKEN_BUDGET
        assert (
            estimate_tools_schema_tokens(tools_a) + estimate_tools_schema_tokens(tools_b)
            > AGGREGATE_DIRECT_TOKEN_BUDGET
        )

        with (
            connected_pool({"server_a": tools_a, "server_b": tools_b}),
            patch(_GENERATOR, AsyncMock(side_effect=_skills_for_every_config)),
        ):
            routed = await route_external_tools(
                spec_of(mcp=["server_a", "server_b"]), script_execution=True, context_window=None
            )

        assert [skill.name for skill in routed.skills] == ["mcp_server_a_skill"]
        assert [tool.name for tool in routed.direct_tools] == [tool.name for tool in tools_b]

    async def test_servers_that_do_not_connect_or_list_no_tools_leave_nothing_to_route(self) -> None:
        with connected_pool({"empty": []}):
            routed = await route_external_tools(
                spec_of(mcp=["empty", "down"]), script_execution=True, context_window=None
            )

        assert (routed.direct_tools, routed.skills) == ([], [])


class TestDirectToolCache:
    async def test_a_direct_tool_shares_the_result_cache_of_scripts(self) -> None:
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
