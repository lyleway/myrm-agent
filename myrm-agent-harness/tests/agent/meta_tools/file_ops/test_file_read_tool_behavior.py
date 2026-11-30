"""file_read_tool: input normalization, secret redaction, rejected paths and error wrapping, MCP hints."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from langchain_core.runnables import RunnableConfig

from myrm_agent_harness.agent.meta_tools.file_ops.file_read_tool import (
    FileReadInput,
    create_file_read_tool,
)
from myrm_agent_harness.utils.errors import ToolError

_DUMMY_CONFIG = RunnableConfig()


class TestFileReadInputNormalization:
    def test_normalize_json_string_paths(self) -> None:
        model = FileReadInput.model_validate({"paths": '["a.txt", "b.txt"]'})
        assert model.paths == ["a.txt", "b.txt"]

    def test_normalize_single_string_path(self) -> None:
        model = FileReadInput.model_validate({"paths": "solo.txt"})
        assert model.paths == ["solo.txt"]

    def test_normalize_list_paths(self) -> None:
        model = FileReadInput(paths=["x.py"])
        assert model.paths == ["x.py"]


@pytest.mark.asyncio
async def test_file_read_tool_media_blocks_come_back_unwrapped_for_a_stale_argument(tmp_path: Path) -> None:
    """An undeclared ``preserve_in_context`` argument is ignored: the media blocks come back as built, not an error."""
    img = tmp_path / "chart.png"
    img.write_bytes(b"\x89PNG\r\n\x1a\n")
    mock_executor = MagicMock()
    mock_executor.workspace_path = str(tmp_path)

    tool = create_file_read_tool()
    ctx = {"supports_vision": True}
    with (
        patch(
            "myrm_agent_harness.agent.meta_tools.file_ops.file_read_tool.get_executor",
            return_value=mock_executor,
        ),
        patch(
            "myrm_agent_harness.agent.meta_tools.file_ops.file_read_tool.extract_context_from_runnable_config",
            return_value=ctx,
        ),
        patch(
            "myrm_agent_harness.agent.meta_tools.file_ops.core.file_read.multimodal.read_image_as_content_blocks",
            new_callable=AsyncMock,
            return_value=[{"type": "text", "text": "vision ok"}],
        ),
    ):
        result = await tool.ainvoke(
            {"paths": [str(img)], "preserve_in_context": True},
            config=_DUMMY_CONFIG,
        )

    assert isinstance(result, list)
    texts = [b["text"] for b in result if isinstance(b, dict)]
    assert any("vision ok" in t for t in texts)
    assert not any("<preserve_context>" in t for t in texts)


@pytest.mark.asyncio
async def test_file_read_tool_raises_tool_error_on_missing_file() -> None:
    tool = create_file_read_tool()
    with (
        patch(
            "myrm_agent_harness.agent.meta_tools.file_ops.file_read_tool.get_executor",
            return_value=MagicMock(workspace_path="/tmp"),
        ),
        patch(
            "myrm_agent_harness.agent.meta_tools.file_ops.file_read_tool.process_text_paths",
            new_callable=AsyncMock,
            side_effect=FileNotFoundError("missing"),
        ),
        pytest.raises(ToolError, match="missing"),
    ):
        await tool.ainvoke({"paths": ["missing.txt"]}, config=_DUMMY_CONFIG)


@pytest.mark.asyncio
async def test_file_read_tool_raises_tool_error_on_permission_error() -> None:
    tool = create_file_read_tool()
    with (
        patch(
            "myrm_agent_harness.agent.meta_tools.file_ops.file_read_tool.get_executor",
            return_value=MagicMock(workspace_path="/tmp"),
        ),
        patch(
            "myrm_agent_harness.agent.meta_tools.file_ops.file_read_tool.process_text_paths",
            new_callable=AsyncMock,
            side_effect=PermissionError("denied"),
        ),
        pytest.raises(ToolError, match="denied"),
    ):
        await tool.ainvoke({"paths": ["secret.txt"]}, config=_DUMMY_CONFIG)


@pytest.mark.asyncio
async def test_file_read_tool_raises_tool_error_on_unexpected() -> None:
    tool = create_file_read_tool()
    with (
        patch(
            "myrm_agent_harness.agent.meta_tools.file_ops.file_read_tool.get_executor",
            side_effect=RuntimeError("boom"),
        ),
        pytest.raises(ToolError, match="Unexpected error"),
    ):
        await tool.ainvoke({"paths": ["x.txt"]}, config=_DUMMY_CONFIG)


@pytest.mark.asyncio
async def test_file_read_tool_text_comes_back_unwrapped_for_a_stale_argument(tmp_path: Path) -> None:
    """An undeclared ``preserve_in_context`` argument is named in the reply; the text is read normally, not wrapped or refused."""
    f = tmp_path / "note.txt"
    f.write_text("note", encoding="utf-8")
    mock_executor = MagicMock()
    mock_executor.workspace_path = str(tmp_path)
    tool = create_file_read_tool()
    assert "preserve_in_context" not in FileReadInput.model_json_schema()["properties"]
    with (
        patch(
            "myrm_agent_harness.agent.meta_tools.file_ops.file_read_tool.get_executor",
            return_value=mock_executor,
        ),
        patch(
            "myrm_agent_harness.agent.meta_tools.file_ops.file_read_tool.process_text_paths",
            new_callable=AsyncMock,
            return_value=["note body"],
        ),
    ):
        result = await tool.ainvoke(
            {"paths": [str(f)], "preserve_in_context": True},
            config=_DUMMY_CONFIG,
        )
    assert result == (
        "note body\n\nNote: preserve_in_context is not a supported argument and had no effect. "
        "file_read_tool accepts: paths, mode, parse_mode, reason."
    )


@pytest.mark.asyncio
async def test_file_read_tool_redacts_secrets(tmp_path: Path) -> None:
    f = tmp_path / "config.txt"
    f.write_text("config", encoding="utf-8")
    g = tmp_path / "deploy.txt"
    g.write_text("deploy", encoding="utf-8")
    mock_executor = MagicMock()
    mock_executor.workspace_path = str(tmp_path)

    async def _file_exists(p: str) -> bool:
        return Path(p).exists()

    async def _is_dir(p: str) -> bool:
        return Path(p).is_dir()

    async def _read_file(p: str) -> str:
        return Path(p).read_text(encoding="utf-8")

    async def _read_file_bytes(p: str) -> bytes:
        return Path(p).read_bytes()

    mock_executor.file_exists = _file_exists
    mock_executor.is_dir = _is_dir
    mock_executor.read_file = _read_file
    mock_executor.read_file_bytes = _read_file_bytes

    tool = create_file_read_tool()
    with (
        patch(
            "myrm_agent_harness.agent.meta_tools.file_ops.file_read_tool.get_executor",
            return_value=mock_executor,
        ),
        patch(
            "myrm_agent_harness.agent.meta_tools.file_ops.core.file_read.text_paths._read_via_service",
            new_callable=AsyncMock,
            side_effect=[
                "app.api.key=mysecretvalue12345678",
                "deploy --api-key=sk-abcdefghijklmnop1234",
            ],
        ),
    ):
        result = await tool.ainvoke(
            {"paths": [str(f), str(g)]},
            config=_DUMMY_CONFIG,
        )
    assert isinstance(result, str)
    assert "mysecretvalue12345678" not in result
    assert "sk-abcdefghijklmnop1234" not in result
    assert "mysecr" in result
    assert "sk-abc" in result


@pytest.mark.asyncio
async def test_file_read_blocks_disabled_skill_path() -> None:
    tool = create_file_read_tool()
    mock_executor = MagicMock()
    mock_executor.resolve_path = AsyncMock(return_value="/workspace/skills/off/secret.md")
    config = RunnableConfig(
        configurable={"context": {"disabled_skill_roots": ["/workspace/skills/off"]}},
    )

    with (
        patch(
            "myrm_agent_harness.agent.meta_tools.file_ops.file_read_tool.get_executor",
            return_value=mock_executor,
        ),
        pytest.raises(ToolError, match="blocked"),
    ):
        await tool.ainvoke({"paths": ["skills/off/secret.md"]}, config=config)


@pytest.mark.asyncio
async def test_file_read_file_not_found_includes_similar_path_hint(
    tmp_path: Path,
) -> None:
    tool = create_file_read_tool()
    (tmp_path / "readme.md").write_text("hello", encoding="utf-8")
    target = str(tmp_path / "redme.md")
    mock_executor = MagicMock()
    mock_executor.resolve_path = AsyncMock(return_value=target)

    with (
        patch(
            "myrm_agent_harness.agent.meta_tools.file_ops.file_read_tool.get_executor",
            return_value=mock_executor,
        ),
        patch(
            "myrm_agent_harness.agent.meta_tools.file_ops.file_read_tool.process_text_paths",
            new_callable=AsyncMock,
            side_effect=FileNotFoundError(f"not found: {target}"),
        ),
        pytest.raises(ToolError) as exc_info,
    ):
        await tool.ainvoke({"paths": [target]}, config=_DUMMY_CONFIG)

    assert exc_info.value.user_hint is not None
    assert "Did you mean" in exc_info.value.user_hint


@pytest.mark.asyncio
async def test_file_read_rejects_url_paths_only() -> None:
    tool = create_file_read_tool()
    with patch(
        "myrm_agent_harness.agent.meta_tools.file_ops.file_read_tool.get_executor",
        return_value=MagicMock(),
    ):
        result = await tool.ainvoke({"paths": ["https://example.com/doc"]}, config=_DUMMY_CONFIG)
    assert isinstance(result, str)
    assert "cannot read URLs" in result


@pytest.mark.asyncio
async def test_file_read_raises_value_error_when_no_valid_paths() -> None:
    tool = create_file_read_tool()
    with (
        patch(
            "myrm_agent_harness.agent.meta_tools.file_ops.file_read_tool.get_executor",
            return_value=MagicMock(),
        ),
        pytest.raises(ToolError) as exc_info,
    ):
        await tool.ainvoke({"paths": []}, config=_DUMMY_CONFIG)
    assert exc_info.value.user_hint is not None
    assert "Invalid parameter" in exc_info.value.user_hint


@pytest.mark.asyncio
async def test_file_read_permission_error_wrapped() -> None:
    tool = create_file_read_tool()
    mock_executor = MagicMock()
    with (
        patch(
            "myrm_agent_harness.agent.meta_tools.file_ops.file_read_tool.get_executor",
            return_value=mock_executor,
        ),
        patch(
            "myrm_agent_harness.agent.meta_tools.file_ops.file_read_tool.process_text_paths",
            new_callable=AsyncMock,
            side_effect=PermissionError("denied"),
        ),
        pytest.raises(ToolError) as exc_info,
    ):
        await tool.ainvoke({"paths": ["secret.txt"]}, config=_DUMMY_CONFIG)
    assert exc_info.value.user_hint is not None
    assert "Permission denied" in exc_info.value.user_hint


@pytest.mark.asyncio
async def test_file_read_disabled_path_when_resolve_raises_value_error() -> None:
    tool = create_file_read_tool()
    mock_executor = MagicMock()
    mock_executor.resolve_path = AsyncMock(side_effect=ValueError("bad path"))
    config = RunnableConfig(
        configurable={"context": {"disabled_skill_roots": ["/workspace/skills/off"]}},
    )
    with (
        patch(
            "myrm_agent_harness.agent.meta_tools.file_ops.file_read_tool.get_executor",
            return_value=mock_executor,
        ),
        pytest.raises(ToolError, match="blocked"),
    ):
        await tool.ainvoke(
            {"paths": ["/workspace/skills/off/secret.md"]},
            config=config,
        )


@pytest.mark.asyncio
async def test_file_read_appends_mcp_next_step_hint_for_mcp_doc_batch() -> None:
    """Reading a batch of /mcp/ function docs must append the [MCP NEXT STEP]
    hint so the agent continues toward a single bash PTC call."""
    tool = create_file_read_tool()
    mock_executor = MagicMock()
    with (
        patch(
            "myrm_agent_harness.agent.meta_tools.file_ops.file_read_tool.ensure_executor",
            return_value=mock_executor,
        ),
        patch(
            "myrm_agent_harness.agent.meta_tools.file_ops.file_read_tool.process_text_paths",
            new_callable=AsyncMock,
            return_value=["=== func a ===", "=== func b ==="],
        ),
    ):
        result = await tool.ainvoke(
            {"paths": ["/mcp/demo_skill/get_a.md", "/mcp/demo_skill/get_b.md"]},
            config=_DUMMY_CONFIG,
        )
    assert isinstance(result, str)
    assert "[MCP NEXT STEP]" in result
    assert "[RESULT]" in result


@pytest.mark.asyncio
async def test_file_read_no_hint_for_plain_workspace_paths() -> None:
    """Plain workspace reads must stay untouched by the MCP next-step hint."""
    tool = create_file_read_tool()
    mock_executor = MagicMock()
    with (
        patch(
            "myrm_agent_harness.agent.meta_tools.file_ops.file_read_tool.ensure_executor",
            return_value=mock_executor,
        ),
        patch(
            "myrm_agent_harness.agent.meta_tools.file_ops.file_read_tool.process_text_paths",
            new_callable=AsyncMock,
            return_value=["workspace content"],
        ),
    ):
        result = await tool.ainvoke(
            {"paths": ["src/foo.py"]},
            config=_DUMMY_CONFIG,
        )
    assert isinstance(result, str)
    assert "[MCP NEXT STEP]" not in result
