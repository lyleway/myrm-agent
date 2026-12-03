"""The whole ``tools/list`` catalogue of one MCP server.

[INPUT]
- errors::MCPToolListIncompleteError (POS: MCP error handling utilities; what an unfinished listing raises)

[OUTPUT]
- list_all_mcp_tools: follows ``nextCursor`` until the server's catalogue is whole, or raises
- MAX_TOOL_LIST_PAGES, MAX_LISTED_TOOLS, MAX_CURSOR_BYTES: the caps that bound a server that never stops paging

[POS]
The one place that reads ``tools/list``. ``ClientSession.list_tools`` returns a single page, so every discovery path
(one-shot enumeration, the persistent session's start, its ``list_changed`` refresh) goes through here. A catalogue
that cannot be completed raises instead of returning the pages gathered so far: a partial list looks like a whole one,
and a refresh that replaced the executable tools with it would leave the model naming tools it cannot call. The
caller's own ``asyncio.timeout`` bounds the whole loop, so the time budget is one clock, not one per page.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

from mcp.types import PaginatedRequestParams

from .errors import MCPToolListIncompleteError

if TYPE_CHECKING:
    from mcp.types import ListToolsResult, Tool

MAX_TOOL_LIST_PAGES = 100
MAX_LISTED_TOOLS = 2048
MAX_CURSOR_BYTES = 64 * 1024


class ToolListingSession(Protocol):
    """The slice of ``mcp.ClientSession`` this module reads."""

    async def list_tools(self, *, params: PaginatedRequestParams | None = None) -> ListToolsResult: ...


async def list_all_mcp_tools(session: ToolListingSession, *, server_name: str) -> list[Tool]:
    """Every tool the server lists, in server order, one entry per name (the first page's entry wins)."""
    tools: dict[str, Tool] = {}
    seen_cursors: set[str] = set()
    cursor: str | None = None
    for _ in range(MAX_TOOL_LIST_PAGES):
        page = await (
            session.list_tools() if cursor is None else session.list_tools(params=PaginatedRequestParams(cursor=cursor))
        )
        for tool in page.tools:
            tools.setdefault(tool.name, tool)
        if len(tools) > MAX_LISTED_TOOLS:
            raise MCPToolListIncompleteError(
                f"more than {MAX_LISTED_TOOLS} tools", server_name=server_name, listed=len(tools)
            )
        cursor = page.next_cursor
        if not cursor:
            return list(tools.values())
        if len(cursor.encode()) > MAX_CURSOR_BYTES:
            raise MCPToolListIncompleteError(
                f"a cursor over {MAX_CURSOR_BYTES} bytes", server_name=server_name, listed=len(tools)
            )
        if cursor in seen_cursors:
            raise MCPToolListIncompleteError("a repeated cursor", server_name=server_name, listed=len(tools))
        seen_cursors.add(cursor)
    raise MCPToolListIncompleteError(
        f"more than {MAX_TOOL_LIST_PAGES} pages", server_name=server_name, listed=len(tools)
    )
