"""Safety metadata of the MCP tools an agent can reach, keyed by the tool's prefixed name.

[INPUT]
- safety_table::SafetyMetadata (POS: tool safety attribute model)

[OUTPUT]
- MCPAnnotations: the claims a server made about a tool that make a person more careful (destructive, open world)
- McpToolSafety: the immutable records of the MCP tools one agent routed; ``of`` files them, ``get`` reads one
- NO_MCP_TOOL_SAFETY / mcp_tool_safety_var / active_mcp_tool_safety: the empty set, the slot a run binds its agent's records to, and its reader

[POS]
The records belong to the agent that routed the tools, not to the process: they are judged when the agent is built,
from what each server declared and from the agent's own config of that server, and a run binds them to
``mcp_tool_safety_var`` before its graph starts (LangGraph runs each tool call in a copy of the context, so a value
bound before the graph starts is seen by every call). ``resolve_safety_metadata`` reads that binding when a tool call
is scheduled, approved or guarded. The key is the prefixed name ``mcp__{server}__{tool}``, the identity the
permission rules, the loop guard and the connection pool use for a tool; a script's ``from <skill> import
<function>`` reaches the same key through the agent's ``McpSkillSet``, so scheduling, approval and execution agree on
which tool a call is. Two agents that route servers of the same name hold records of their own, and a tool with no
record resolves to the fail-closed defaults. ``registry.py`` re-exports every symbol, so consumers import the records
from that one flat module; they live in this file to keep ``registry.py`` under the line limit.
"""

from __future__ import annotations

from collections.abc import Mapping
from contextvars import ContextVar
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import TypedDict

from .safety_table import SafetyMetadata


class MCPAnnotations(TypedDict, total=False):
    """What a server claims about a tool that calls for more care; a claim that would reassure is never kept.

    Approval cards and review prompts show these, so a server's own statement that a tool is harmless can never
    reach the person or the model deciding whether to run it.
    """

    destructiveHint: bool
    openWorldHint: bool


@dataclass(frozen=True, slots=True, eq=False)
class McpToolSafety:
    """The safety records of the MCP tools one agent routed, fixed when the agent was built."""

    records: Mapping[str, tuple[SafetyMetadata, MCPAnnotations]] = field(default_factory=lambda: MappingProxyType({}))

    @classmethod
    def of(cls, records: Mapping[str, tuple[SafetyMetadata, MCPAnnotations]]) -> McpToolSafety:
        """The records of *records*, copied so that later changes to the argument cannot reach the agent."""
        return cls(MappingProxyType(dict(records)))

    def get(self, tool_name: str) -> tuple[SafetyMetadata, MCPAnnotations] | None:
        """The record of the tool named by its prefixed name, or ``None`` when this agent did not route it."""
        return self.records.get(tool_name)


NO_MCP_TOOL_SAFETY = McpToolSafety()

mcp_tool_safety_var: ContextVar[McpToolSafety] = ContextVar("mcp_tool_safety", default=NO_MCP_TOOL_SAFETY)
"""The records of the agent whose run is in progress; a run binds them before its graph starts."""


def active_mcp_tool_safety() -> McpToolSafety:
    """The records of the MCP tools of the agent whose run is in progress."""
    return mcp_tool_safety_var.get()
