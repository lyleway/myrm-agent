"""The safety records of an agent's MCP tools, bound for the code a test runs.

[INPUT]
- myrm_agent_harness.core.security.tool_registry::McpToolSafety, MCPAnnotations, SafetyMetadata, active_mcp_tool_safety, mcp_tool_safety_var (POS: the records of the running agent, which every scheduler and guard reads)
- myrm_agent_harness.core.context_vars::scoped_value (POS: bind a context variable for a block and restore it)

[OUTPUT]
- bound_tool_safety: bind the records of several tools for a block, on top of the records already bound
- bound_tool_record: bind the record of one tool for a block

[POS]
Pytest-only helper. An agent's run binds the records of the tools it routed before its graph starts; a test that calls a
scheduler, a guard or an approval stage directly plays that run by binding them itself, so the code under test reads
them the way it does in production.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import cast

from myrm_agent_harness.core.context_vars import scoped_value
from myrm_agent_harness.core.security.tool_registry import (
    MCPAnnotations,
    McpToolSafety,
    SafetyMetadata,
    active_mcp_tool_safety,
    mcp_tool_safety_var,
)


@contextmanager
def bound_tool_safety(records: Mapping[str, tuple[SafetyMetadata, MCPAnnotations]]) -> Iterator[McpToolSafety]:
    """Bind ``records`` (keyed by prefixed tool name) for the block, on top of the records already bound."""
    safety = McpToolSafety.of({**active_mcp_tool_safety().records, **records})
    with scoped_value(mcp_tool_safety_var, safety):
        yield safety


@contextmanager
def bound_tool_record(
    tool_name: str, record: SafetyMetadata, claims: Mapping[str, object] | None = None
) -> Iterator[McpToolSafety]:
    """Bind the record of one tool for the block, with no claims unless given.

    A server may claim any key; the code reads only the ones ``MCPAnnotations`` names.
    """
    with bound_tool_safety({tool_name: (record, cast("MCPAnnotations", dict(claims or {})))}) as safety:
        yield safety
