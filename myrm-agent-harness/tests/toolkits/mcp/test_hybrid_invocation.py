"""Tests for the MCP config projection a script skill carries and for MCP result normalization."""

from __future__ import annotations

from types import SimpleNamespace

from mcp.types import (
    CallToolResult,
    ImageContent,
    ResourceLink,
    TextContent,
)

from myrm_agent_harness.agent._factory.mcp_routing import _config_to_dict
from myrm_agent_harness.toolkits.mcp.config import MCPConfig
from myrm_agent_harness.toolkits.mcp.result_processing import normalize_mcp_result


class TestMCPConfigClean:
    """Verify MCPConfig no longer has invocation_mode or direct_tool_threshold fields."""

    def test_no_invocation_mode_field(self) -> None:
        cfg = MCPConfig(name="test", type="stdio", command="echo")
        assert not hasattr(cfg, "invocation_mode") or "invocation_mode" not in cfg.model_fields

    def test_no_direct_tool_threshold_field(self) -> None:
        cfg = MCPConfig(name="test", type="stdio", command="echo")
        assert not hasattr(cfg, "direct_tool_threshold") or "direct_tool_threshold" not in cfg.model_fields

    def test_ptc_config_projection_keeps_host_serial(self) -> None:
        cfg = MCPConfig(name="stateful-host", type="stdio", command="echo", host_serial=True)
        payload = _config_to_dict(cfg)
        assert payload["host_serial"] is True

    def test_ptc_config_projection_keeps_keepalive_interval(self) -> None:
        cfg = MCPConfig(
            name="remote-host",
            type="sse",
            url="https://example.com/sse",
            keepalive_interval=45,
        )
        payload = _config_to_dict(cfg)
        assert payload["keepalive_interval"] == 45


class TestNormalizeMcpResult:
    """Test normalize_mcp_result handles all MCP tool result formats."""

    def test_text_content_blocks(self) -> None:
        result = CallToolResult(content=[TextContent(type="text", text="Hello world")])
        assert normalize_mcp_result(result) == "Hello world"

    def test_multiple_text_blocks(self) -> None:
        result = CallToolResult(
            content=[
                TextContent(type="text", text="line1"),
                TextContent(type="text", text="line2"),
            ]
        )
        assert normalize_mcp_result(result) == "line1\nline2"

    def test_image_block_passthrough(self) -> None:
        result = CallToolResult(content=[ImageContent(type="image", data="base64...", mimeType="image/png")])
        normalized = normalize_mcp_result(result)
        assert isinstance(normalized, list)
        assert normalized[0]["type"] == "image"

    def test_plain_string_passthrough(self) -> None:
        assert normalize_mcp_result("direct string") == "direct string"

    def test_empty_blocks(self) -> None:
        assert normalize_mcp_result(CallToolResult(content=[])) == ""

    def test_non_tuple_non_string(self) -> None:
        assert normalize_mcp_result(12345) == "12345"

    def test_mixed_content_blocks(self) -> None:
        """File blocks are degraded to text, so mixed text+file returns a plain string."""
        result = CallToolResult(
            content=[
                TextContent(type="text", text="ticket info"),
                ResourceLink(
                    type="resource_link",
                    uri="file:///tmp/x",
                    name="x",
                    mimeType="text/plain",
                ),
            ]
        )
        normalized = normalize_mcp_result(result)
        assert isinstance(normalized, str)
        assert "ticket info" in normalized
        assert "[file" in normalized

    def test_structured_content_appended(self) -> None:
        result = CallToolResult(
            content=[TextContent(type="text", text="done")],
            structuredContent={"status": "ok", "count": 42},
        )
        normalized = normalize_mcp_result(result)
        assert isinstance(normalized, str)
        assert "done" in normalized
        assert '"status": "ok"' in normalized

    def test_image_with_text_mixed(self) -> None:
        result = CallToolResult(
            content=[
                TextContent(type="text", text="screenshot taken"),
                ImageContent(type="image", data="iVBOR...", mimeType="image/png"),
            ]
        )
        normalized = normalize_mcp_result(result)
        assert isinstance(normalized, list)
        assert len(normalized) == 2
        assert normalized[0]["type"] == "text"
        assert normalized[1]["type"] == "image"

    def test_is_error_result(self) -> None:
        """isError=True collapses to a single error string."""
        result = CallToolResult(
            content=[TextContent(type="text", text="invalid request")],
            isError=True,
        )
        normalized = normalize_mcp_result(result)
        assert isinstance(normalized, str)
        assert "[MCP tool error]" in normalized
        assert "invalid request" in normalized

    def test_multimodal_with_structured_content(self) -> None:
        result = CallToolResult(
            content=[
                ImageContent(type="image", data="abc123", mimeType="image/png"),
                TextContent(type="text", text="caption"),
            ],
            structuredContent={"rows": 5},
        )
        normalized = normalize_mcp_result(result)
        assert isinstance(normalized, list)
        assert len(normalized) == 3
        assert normalized[2]["type"] == "text"
        assert '"rows": 5' in normalized[2]["text"]

    def test_embedded_resource_text_passthrough(self) -> None:
        """EmbeddedResource with TextResourceContents passes through as text."""
        from mcp.types import EmbeddedResource, TextResourceContents

        result = CallToolResult(
            content=[
                EmbeddedResource(
                    type="resource",
                    resource=TextResourceContents(
                        uri="file:///tmp/log.txt",
                        text="log data",
                        mimeType="text/plain",
                    ),
                )
            ]
        )
        normalized = normalize_mcp_result(result)
        assert isinstance(normalized, str)
        assert "log data" in normalized

    def test_audio_block_degraded_to_marker(self) -> None:
        """AudioContent degrades to a short marker, not a base64 dump."""
        from mcp.types import AudioContent

        result = CallToolResult(content=[AudioContent(type="audio", data="audio_b64", mimeType="audio/mpeg")])
        normalized = normalize_mcp_result(result)
        assert isinstance(normalized, str)
        assert "[audio content omitted]" in normalized

    def test_content_blocks_not_list_not_str(self) -> None:
        result = normalize_mcp_result(SimpleNamespace(content=42))
        assert isinstance(result, str)
        assert "content=42" in result

    def test_structured_content_does_not_mutate_original(self) -> None:
        original_blocks = [TextContent(type="text", text="original")]
        result = CallToolResult(
            content=original_blocks,
            structuredContent={"added": True},
        )
        normalize_mcp_result(result)
        assert len(original_blocks) == 1
