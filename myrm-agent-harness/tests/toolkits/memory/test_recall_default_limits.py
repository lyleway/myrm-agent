"""Each recall entry point applies its own result count when `limit` is unset: memory ten, sessions five.

`memory_search_tool` (agent), `memory_recall` (MCP) and the sessions corpus read the number from different places, so a
change to one default must not move another. The numbers are read off what the backend receives and off the schema the
client is offered.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from langchain_core.tools import BaseTool

from myrm_agent_harness.toolkits.memory.agent_surface.mcp_server import MemoryMCPServer
from myrm_agent_harness.toolkits.memory.agent_surface.memory_agent_tools.search_tool import build_memory_search_tool
from myrm_agent_harness.toolkits.memory.agent_surface.memory_recall_budget import (
    DEFAULT_RECALL_LIMIT,
    MAX_RECALL_LIMIT,
)
from myrm_agent_harness.toolkits.memory.agent_surface.memory_search_policy import (
    MemorySearchBackends,
    MemorySearchPolicy,
)
from myrm_agent_harness.toolkits.memory.conversation_search.types import (
    DEFAULT_CONVERSATION_SEARCH_LIMIT,
    MAX_CONVERSATION_SEARCH_LIMIT,
    ConversationSearchRequest,
    ConversationSearchResponse,
)

_MEMORY_AND_SESSIONS = MemorySearchPolicy(allow_sessions=True)


class _RecordingProvider:
    """Conversation provider double that records the request it receives."""

    def __init__(self) -> None:
        self.requests: list[ConversationSearchRequest] = []

    async def search(self, request: ConversationSearchRequest) -> ConversationSearchResponse:
        self.requests.append(request)
        return ConversationSearchResponse(mode="search", query=request.query, hits=[])


def _manager() -> MagicMock:
    manager = MagicMock()
    manager.search = AsyncMock(return_value=[])
    manager.active_session = None
    manager.last_retrieval_trace = None
    manager._config = SimpleNamespace(retrieval=SimpleNamespace(timeout_seconds=5.0))
    return manager


def _search_tool(manager: MagicMock, provider: _RecordingProvider) -> BaseTool:
    return build_memory_search_tool(
        manager,
        _MEMORY_AND_SESSIONS,
        MemorySearchBackends(conversation_provider=provider),
        description="d",
    )


def test_the_limits_of_the_recall_contract() -> None:
    assert (DEFAULT_RECALL_LIMIT, MAX_RECALL_LIMIT) == (10, 15)
    assert (DEFAULT_CONVERSATION_SEARCH_LIMIT, MAX_CONVERSATION_SEARCH_LIMIT) == (5, 8)


@pytest.mark.parametrize(
    ("arguments", "memory_limit", "sessions_limit"),
    [
        pytest.param({}, 10, 5, id="unset"),
        pytest.param({"limit": "abc"}, 10, 5, id="unparseable-counts-as-unset"),
        pytest.param({"limit": ""}, 10, 5, id="blank-counts-as-unset"),
        pytest.param({"limit": 12}, 12, 8, id="explicit-12"),
        pytest.param({"limit": "12"}, 12, 8, id="explicit-12-as-text"),
        pytest.param({"limit": 3}, 3, 3, id="explicit-below-both-caps"),
        pytest.param({"limit": 100}, 15, 8, id="explicit-over-both-caps"),
        pytest.param({"limit": 0}, 1, 1, id="explicit-zero-raised-to-one"),
    ],
)
async def test_one_search_over_both_corpora_gives_each_its_own_count(
    arguments: dict[str, object], memory_limit: int, sessions_limit: int
) -> None:
    manager, provider = _manager(), _RecordingProvider()

    await _search_tool(manager, provider).ainvoke({"query": "deploy", "corpus": "all", **arguments})

    assert manager.search.call_args.kwargs["limit"] == memory_limit
    assert [request.limit for request in provider.requests] == [sessions_limit]


async def test_a_memory_only_search_with_no_limit_asks_for_ten() -> None:
    manager, provider = _manager(), _RecordingProvider()

    await _search_tool(manager, provider).ainvoke({"query": "deploy"})

    assert manager.search.call_args.kwargs["limit"] == 10
    assert provider.requests == []


async def test_a_sessions_only_search_with_no_limit_asks_for_five() -> None:
    manager, provider = _manager(), _RecordingProvider()

    await _search_tool(manager, provider).ainvoke({"query": "deploy", "corpus": "sessions"})

    assert [request.limit for request in provider.requests] == [5]
    manager.search.assert_not_called()


async def test_mcp_recall_with_no_limit_asks_for_ten() -> None:
    manager = AsyncMock()
    manager.search = AsyncMock(return_value=[])
    manager.last_retrieval_trace = None
    server = MemoryMCPServer(manager, server_name="test-memory")

    await server.mcp.call_tool("memory_recall", {"query": "deploy"})

    assert manager.search.call_args.kwargs["limit"] == 10


async def test_mcp_recall_offers_the_default_and_documents_it() -> None:
    server = MemoryMCPServer(AsyncMock(), server_name="test-memory")

    offered = {tool.name: tool for tool in await server.mcp.list_tools()}["memory_recall"]
    documented = {tool.name: tool for tool in server.mcp._tool_manager.list_tools()}["memory_recall"]

    assert offered.input_schema["properties"]["limit"]["default"] == DEFAULT_RECALL_LIMIT
    assert f"(1-{MAX_RECALL_LIMIT}, default {DEFAULT_RECALL_LIMIT})" in (documented.fn.__doc__ or "")
