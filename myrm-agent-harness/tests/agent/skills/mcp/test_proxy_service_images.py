"""The MCP proxy never hands a script the pixels of a picture a tool returned, nor lets the result cache keep them."""

from __future__ import annotations

import base64
from collections.abc import Iterator
from typing import cast
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from myrm_agent_harness.agent.skills.mcp.cache_policy import get_cache_buckets
from myrm_agent_harness.agent.skills.mcp.proxy_service import MCPSkillProxyService
from myrm_agent_harness.agent.skills.mcp.result_images import ResultImageStore
from myrm_agent_harness.agent.skills.mcp.skill_set import McpSkillSet
from myrm_agent_harness.backends.skills.types import MCPSkillData, SkillMetadata
from myrm_agent_harness.toolkits.code_execution.executors.base import CodeExecutor

_MANAGER = "myrm_agent_harness.toolkits.mcp.connection_manager.get_mcp_connection_manager"
_PNG = b"\x89PNG\r\n\x1a\n" + b"pixels-of-a-chart" * 8
_PIXELS = base64.b64encode(_PNG).decode("ascii")
_DIR = ".context/abc/mcp_images"


class _Disk:
    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}

    async def write_file_bytes(self, path: str, content: bytes) -> None:
        self.files[path] = content


@pytest.fixture(autouse=True)
def _clean_state() -> Iterator[None]:
    get_cache_buckets().clear()
    yield
    get_cache_buckets().clear()


def _skill(*, cacheable: bool = False) -> SkillMetadata:
    server: dict[str, object] = {"name": "srv", "type": "stdio", "command": "echo"}
    if cacheable:
        server |= {"cache_ttl_seconds": 60, "cacheable_tools": ["screenshot"]}
    return SkillMetadata(
        name="mcp_shots",
        description="Screenshots",
        mcp=MCPSkillData(
            server="srv",
            tools=["screenshot"],
            config=[server],
            tool_schemas={"screenshot": {"inputSchema": {"type": "object", "properties": {}}}},
        ),
    )


def _manager_returning(raw: object) -> tuple[MagicMock, AsyncMock]:
    call = AsyncMock(return_value=raw)
    conn = MagicMock()
    conn.call = call
    manager = MagicMock()
    manager.get_connection = AsyncMock(return_value=conn)
    return manager, call


_RAW = (
    [{"type": "text", "text": "shot"}, {"type": "image", "base64": _PIXELS, "mime_type": "image/png"}],
    None,
)


class TestPicturesInAToolResult:
    @pytest.mark.asyncio
    async def test_the_script_gets_a_reference_to_the_saved_file(self) -> None:
        disk = _Disk()
        store = ResultImageStore(cast("CodeExecutor", disk), _DIR)
        manager, _ = _manager_returning(_RAW)

        with patch(_MANAGER, AsyncMock(return_value=manager)):
            result = await MCPSkillProxyService(McpSkillSet.of([_skill()]), store).invoke_tool(
                "mcp_shots", "screenshot", {}, session_id="s1"
            )

        assert isinstance(result, list)
        assert result[0] == "shot"
        reference = result[1]
        assert isinstance(reference, dict)
        assert reference["type"] == "image"
        assert reference["mime_type"] == "image/png"
        assert reference["bytes"] == len(_PNG)
        assert disk.files == {str(reference["path"]): _PNG}
        assert store.saved == (reference["path"],)
        assert _PIXELS not in repr(result)

    @pytest.mark.asyncio
    async def test_a_proxy_without_a_store_turns_the_picture_into_a_note_never_pixels(self) -> None:
        manager, _ = _manager_returning(_RAW)

        with patch(_MANAGER, AsyncMock(return_value=manager)):
            result = await MCPSkillProxyService(McpSkillSet.of([_skill()])).invoke_tool(
                "mcp_shots", "screenshot", {}, session_id="s1"
            )

        assert result == ["shot", "[picture not kept: there is no workspace to save it in]"]

    @pytest.mark.asyncio
    async def test_the_result_cache_keeps_the_reference_not_the_pixels(self) -> None:
        disk = _Disk()
        manager, call = _manager_returning(_RAW)
        service = MCPSkillProxyService(
            McpSkillSet.of([_skill(cacheable=True)]), ResultImageStore(cast("CodeExecutor", disk), _DIR)
        )

        with patch(_MANAGER, AsyncMock(return_value=manager)):
            first = await service.invoke_tool("mcp_shots", "screenshot", {}, session_id="s1")
            second = await service.invoke_tool("mcp_shots", "screenshot", {}, session_id="s1")

        assert call.await_count == 1, "the second call is answered from the cache"
        assert second == first
        assert _PIXELS not in repr(second)
