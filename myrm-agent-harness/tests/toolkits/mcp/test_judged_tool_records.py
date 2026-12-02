"""The key of an MCP tool's safety record, and the record an agent's own config of its server makes of it.

A record is keyed by the tool's prefixed name ``mcp__{server}__{tool}``, the name ``prefix_tool_names`` gives the
tool and the one every consumer reads it by. The record is the agent's: the same tool of the same server is judged
again from each agent's config of the server, so one agent's judgment never stands in for another's.
"""

from __future__ import annotations

import pytest
from langchain_core.tools import StructuredTool

from myrm_agent_harness.toolkits.mcp.annotations import ANNOTATIONS_METADATA_KEY, judge_tools
from myrm_agent_harness.toolkits.mcp.config import mcp_tool_prefix
from myrm_agent_harness.toolkits.mcp.tool_processing import prefix_tool_names

_SERVER_NAMES = ["github", "my-server", "My Server!", "a__b", "中文服务", "a", "a_b", "ab", "a_b_c", "", " "]


def _tool(name: str, declared: dict[str, bool] | None = None) -> StructuredTool:
    async def run() -> str:
        return "ok"

    return StructuredTool(
        name=name,
        description="a tool",
        args_schema={"type": "object", "properties": {}},
        coroutine=run,
        metadata={ANNOTATIONS_METADATA_KEY: declared} if declared else None,
    )


def _prefixed(server: str, *names: str, declared: dict[str, bool] | None = None) -> list[StructuredTool]:
    """The tools of ``server`` as the pool hands them to an agent: named by the prefix of the server."""
    tools = [_tool(name, declared) for name in names]
    prefix_tool_names(tools, server)
    return tools


@pytest.mark.parametrize("server", _SERVER_NAMES)
def test_the_prefix_is_the_one_prefix_tool_names_builds_names_with(server: str) -> None:
    tools = [_tool("do_it")]

    prefix_tool_names(tools, server)

    assert tools[0].name == f"{mcp_tool_prefix(server)}do_it"


def test_a_servers_prefix_never_starts_the_tool_names_of_another_server() -> None:
    distinct = sorted({mcp_tool_prefix(name) for name in _SERVER_NAMES})

    for prefix in distinct:
        for other in distinct:
            if other != prefix:
                assert not f"{other}tool".startswith(prefix), (prefix, other)


@pytest.mark.parametrize("server", _SERVER_NAMES)
def test_each_record_is_keyed_by_the_prefixed_name_of_its_tool(server: str) -> None:
    tools = _prefixed(server, "read", "write")

    records = judge_tools(tools, host_serial=False)

    assert set(records) == {f"{mcp_tool_prefix(server)}read", f"{mcp_tool_prefix(server)}write"}


def test_a_server_judged_for_two_agents_is_two_sets_of_records() -> None:
    tools = _prefixed("srv", "list", declared={"readOnlyHint": True})

    unpinned = judge_tools(tools, host_serial=False)
    pinned = judge_tools(tools, host_serial=True)

    (name,) = unpinned
    assert unpinned[name][0].is_concurrent_safe is True
    assert pinned[name][0].is_concurrent_safe is False


def test_judging_the_tools_again_makes_the_records_of_what_they_declare_now() -> None:
    (name,) = [tool.name for tool in _prefixed("srv", "act")]

    destructive = judge_tools(_prefixed("srv", "act", declared={"destructiveHint": True}), host_serial=False)
    plain = judge_tools(_prefixed("srv", "act"), host_serial=False)

    assert destructive[name] == (destructive[name][0], {"destructiveHint": True})
    assert destructive[name][0].is_destructive is True
    assert plain[name][0].is_destructive is False
    assert plain[name][1] == {}
