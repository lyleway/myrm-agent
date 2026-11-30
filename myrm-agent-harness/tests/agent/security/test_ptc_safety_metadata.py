"""Tests for the registry of safety metadata that MCP tools record for the approval stages.

[INPUT]
- myrm_agent_harness.agent.security.tool_registry (POS: register_ptc_safety_metadata, get_ptc_safety_metadata, resolve_safety_metadata)

[OUTPUT]
- Registration, replacement and resolution of the metadata recorded per tool name.

[POS]
Registry tests; the built-in table always takes priority over what an MCP server records.
"""

from myrm_agent_harness.agent.security.tool_registry import (
    _PTC_TOOL_SAFETY,
    MCPAnnotations,
    SafetyMetadata,
    get_ptc_safety_metadata,
    register_ptc_safety_metadata,
    resolve_safety_metadata,
)


class TestPTCSafetyMetadataRegistry:
    """Tests for register_ptc_safety_metadata and get_ptc_safety_metadata."""

    def test_register_and_get(self):
        meta = SafetyMetadata(is_destructive=True)
        annotations: MCPAnnotations = {"destructiveHint": True, "openWorldHint": True}
        register_ptc_safety_metadata("delete_file", meta, annotations)

        result = get_ptc_safety_metadata("delete_file")
        assert result is not None
        assert result[0] == meta
        assert result[1] == annotations

    def test_get_nonexistent_returns_none(self):
        assert get_ptc_safety_metadata("no_tool") is None

    def test_register_keys_the_table_by_tool_name(self):
        meta = SafetyMetadata(is_destructive=True)
        register_ptc_safety_metadata("mcp_delete_tool", meta, {"destructiveHint": True})
        assert _PTC_TOOL_SAFETY["mcp_delete_tool"] == (meta, {"destructiveHint": True})

    def test_registering_a_name_again_replaces_its_record(self):
        register_ptc_safety_metadata("mcp__demo__act", SafetyMetadata(is_destructive=True), {"destructiveHint": True})
        register_ptc_safety_metadata("mcp__demo__act", SafetyMetadata(), {})

        assert get_ptc_safety_metadata("mcp__demo__act") == (SafetyMetadata(), {})

    def test_resolve_safety_metadata_reads_the_registered_record(self):
        # What `judge` registers for a tool its server declares read-only: parallel-safe, never read-only itself.
        meta = SafetyMetadata(is_concurrent_safe=True)
        register_ptc_safety_metadata("mcp_list_items", meta, {})
        resolved = resolve_safety_metadata("mcp_list_items")
        assert resolved.is_concurrent_safe is True
        assert resolved.is_read_only is False

    def test_resolve_safety_metadata_builtin_takes_priority(self):
        """Built-in TOOL_SAFETY_METADATA entries always override MCP dynamic entries."""
        register_ptc_safety_metadata(
            "file_read_tool",
            SafetyMetadata(is_destructive=True),
            {"destructiveHint": True},
        )
        resolved = resolve_safety_metadata("file_read_tool")
        assert resolved.is_read_only is True
        assert resolved.is_destructive is False

    def test_resolve_safety_metadata_unknown_tool_returns_defaults(self):
        resolved = resolve_safety_metadata("completely_unknown_tool_xyz")
        assert resolved.is_read_only is False
        assert resolved.is_concurrent_safe is False
        assert resolved.is_destructive is False
