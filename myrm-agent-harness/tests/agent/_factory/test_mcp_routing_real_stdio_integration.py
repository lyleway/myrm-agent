"""Integration proof: a real stdio MCP server whose schemas exceed the direct pool is offered to scripts."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from myrm_agent_harness.agent._factory.direct_budget import AGGREGATE_DIRECT_TOKEN_BUDGET
from myrm_agent_harness.agent._factory.external_tools import route_external_tools
from myrm_agent_harness.toolkits.mcp.config import MCPConfig
from myrm_agent_harness.toolkits.mcp.connection_manager import MCPConnectionManager
from myrm_agent_harness.utils.token_estimation import estimate_tools_schema_tokens
from tests.support.external_routing import spec_of

# Each probe tool costs ~96 schema tokens: 200 tools are ~19K, well above the 15,000-token pool.
_MEGA_TOOL_COUNT = 200


def _write_mega_mcp_server(script_path: Path, tool_count: int = _MEGA_TOOL_COUNT) -> None:
    lines = [
        "from mcp.server.mcpserver import MCPServer",
        "",
        'server = MCPServer("mega-routing-probe")',
        "",
    ]
    for i in range(tool_count):
        lines.extend(
            [
                "@server.tool()",
                f"def mega_tool_{i}(",
                "    query: str,",
                "    limit: int = 10,",
                '    filter_mode: str = "all",',
                ") -> str:",
                f'    """Mega routing probe tool {i} with extended semantics for schema token budget."""',
                '    return f"{query}:{limit}:{filter_mode}"',
                "",
            ]
        )
    lines.extend(
        [
            'if __name__ == "__main__":',
            '    server.run(transport="stdio")',
        ]
    )
    script_path.write_text("\n".join(lines), encoding="utf-8")


@pytest.fixture
def _reset_manager() -> object:
    MCPConnectionManager._instance = None
    yield
    MCPConnectionManager._instance = None


@pytest.mark.asyncio
@pytest.mark.integration
async def test_route_external_tools_real_stdio_mega_server_goes_to_scripts(
    tmp_path: Path,
    _reset_manager: object,
) -> None:
    """Real MCPServer stdio server with 200 tools must be offered to scripts (no mocks)."""
    script = tmp_path / "mega_routing_probe.py"
    _write_mega_mcp_server(script)

    cfg = MCPConfig(
        name="mega-routing-probe",
        type="stdio",
        command=sys.executable,
        args=[str(script)],
        description="Real mega MCP routing integration probe",
        connect_timeout=45.0,
    )

    manager = await MCPConnectionManager.get_instance()
    try:
        conn = await manager.get_connection([cfg])
        server_tools = conn.tools_by_server.get(cfg.name) or []
        assert len(server_tools) == _MEGA_TOOL_COUNT, f"expected {_MEGA_TOOL_COUNT} tools, got {len(server_tools)}"
        schema_tokens = estimate_tools_schema_tokens(server_tools)
        assert schema_tokens > AGGREGATE_DIRECT_TOKEN_BUDGET, f"probe costs only {schema_tokens} tokens"

        result = await route_external_tools(spec_of(mcp=[cfg]), script_execution=True, context_window=None)

        assert result.direct_tools == [], (
            f"expected the script path (0 direct tools), got {len(result.direct_tools)}; "
            f"schema tokens {schema_tokens} vs pool {AGGREGATE_DIRECT_TOKEN_BUDGET}"
        )
        assert len(result.skills) == 1, f"expected 1 script skill, got {len(result.skills)}"

        skill = result.skills[0]
        assert skill.mcp is not None
        assert skill.mcp.server == "mega-routing-probe"
        assert len(skill.mcp.tools) == _MEGA_TOOL_COUNT
    finally:
        await manager.stop()
