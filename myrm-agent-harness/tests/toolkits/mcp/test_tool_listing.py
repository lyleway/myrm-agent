"""``list_all_mcp_tools``: the whole ``tools/list`` catalogue, or an error, never a silent first page."""

from __future__ import annotations

import pytest
from mcp.types import ListToolsResult, PaginatedRequestParams, Tool

from myrm_agent_harness.toolkits.mcp import tool_listing
from myrm_agent_harness.toolkits.mcp.errors import MCPToolListIncompleteError
from myrm_agent_harness.toolkits.mcp.tool_listing import list_all_mcp_tools


def _tool(name: str) -> Tool:
    return Tool(name=name, input_schema={"type": "object"})


class _PagedSession:
    """A server whose catalogue is cut into ``pages``; page ``i`` is reached by the cursor ``c{i}``."""

    def __init__(self, pages: list[list[str]], *, fail_on_page: int | None = None) -> None:
        self._pages = pages
        self._fail_on_page = fail_on_page
        self.requested_cursors: list[str | None] = []

    async def list_tools(self, *, params: PaginatedRequestParams | None = None) -> ListToolsResult:
        cursor = params.cursor if params is not None else None
        self.requested_cursors.append(cursor)
        index = 0 if cursor is None else int(cursor[1:])
        if index == self._fail_on_page:
            raise ConnectionError("server went away")
        has_more = index + 1 < len(self._pages)
        return ListToolsResult(
            tools=[_tool(name) for name in self._pages[index]],
            next_cursor=f"c{index + 1}" if has_more else None,
        )


@pytest.mark.asyncio
async def test_every_page_is_read_in_server_order() -> None:
    session = _PagedSession([["t0", "t1", "t2"], ["t3", "t4", "t5"], ["t6"]])

    tools = await list_all_mcp_tools(session, server_name="srv")

    assert [tool.name for tool in tools] == [f"t{i}" for i in range(7)]
    assert session.requested_cursors == [None, "c1", "c2"]


@pytest.mark.asyncio
async def test_a_single_page_catalogue_costs_one_request() -> None:
    session = _PagedSession([["only"]])

    assert [tool.name for tool in await list_all_mcp_tools(session, server_name="srv")] == ["only"]
    assert session.requested_cursors == [None]


@pytest.mark.asyncio
async def test_an_empty_catalogue_is_an_empty_list() -> None:
    assert await list_all_mcp_tools(_PagedSession([[]]), server_name="srv") == []


@pytest.mark.asyncio
async def test_a_name_listed_twice_keeps_its_first_entry() -> None:
    first, second = _tool("dup"), _tool("dup")

    class _Dup:
        async def list_tools(self, *, params: PaginatedRequestParams | None = None) -> ListToolsResult:
            if params is None:
                return ListToolsResult(tools=[first], next_cursor="c1")
            return ListToolsResult(tools=[second, _tool("b")], next_cursor=None)

    tools = await list_all_mcp_tools(_Dup(), server_name="srv")

    assert [tool.name for tool in tools] == ["dup", "b"]
    assert tools[0] is first


@pytest.mark.asyncio
async def test_an_empty_string_cursor_ends_the_listing() -> None:
    class _EmptyCursor:
        calls = 0

        async def list_tools(self, *, params: PaginatedRequestParams | None = None) -> ListToolsResult:
            self.calls += 1
            return ListToolsResult(tools=[_tool("a")], next_cursor="")

    session = _EmptyCursor()

    assert [tool.name for tool in await list_all_mcp_tools(session, server_name="srv")] == ["a"]
    assert session.calls == 1


@pytest.mark.asyncio
async def test_a_failing_page_raises_instead_of_returning_the_pages_before_it() -> None:
    session = _PagedSession([["t0"], ["t1"], ["t2"]], fail_on_page=2)

    with pytest.raises(ConnectionError):
        await list_all_mcp_tools(session, server_name="srv")


@pytest.mark.asyncio
async def test_a_repeated_cursor_raises_and_names_the_server() -> None:
    class _Loop:
        async def list_tools(self, *, params: PaginatedRequestParams | None = None) -> ListToolsResult:
            return ListToolsResult(tools=[_tool("a")], next_cursor="same")

    with pytest.raises(MCPToolListIncompleteError, match="repeated cursor") as excinfo:
        await list_all_mcp_tools(_Loop(), server_name="looper")

    assert excinfo.value.server_name == "looper"
    assert "looper" in str(excinfo.value)


@pytest.mark.asyncio
async def test_a_catalogue_past_the_page_cap_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tool_listing, "MAX_TOOL_LIST_PAGES", 3)
    session = _PagedSession([[f"t{i}"] for i in range(10)])

    with pytest.raises(MCPToolListIncompleteError, match="more than 3 pages"):
        await list_all_mcp_tools(session, server_name="srv")

    assert len(session.requested_cursors) == 3


@pytest.mark.asyncio
async def test_a_catalogue_past_the_tool_cap_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tool_listing, "MAX_LISTED_TOOLS", 4)
    session = _PagedSession([["t0", "t1", "t2"], ["t3", "t4", "t5"], ["t6"]])

    with pytest.raises(MCPToolListIncompleteError, match="more than 4 tools") as excinfo:
        await list_all_mcp_tools(session, server_name="srv")

    assert excinfo.value.listed == 6


@pytest.mark.asyncio
async def test_a_cursor_over_the_byte_cap_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tool_listing, "MAX_CURSOR_BYTES", 8)

    class _Fat:
        async def list_tools(self, *, params: PaginatedRequestParams | None = None) -> ListToolsResult:
            return ListToolsResult(tools=[_tool("a")], next_cursor="é" * 5)

    with pytest.raises(MCPToolListIncompleteError, match="cursor over 8 bytes"):
        await list_all_mcp_tools(_Fat(), server_name="srv")
