"""L1 description resolution for MCP skills.

[INPUT]
- agent.skills.mcp.tool_like::ToolLike (POS: what the script skill documents read from a tool)
- agent.skills.mcp.doc_rendering (POS: shared text helpers for L1/L2)

[OUTPUT]
- resolve_description(): user description > instructions first sentence > tool summary
- build_description_from_tools(): compact summary from up to three tool descriptions

[POS]
Pure L1 description policy. Kept out of the generator so the catalog text has one
implementation and the generator stays an orchestrator.
"""

from __future__ import annotations

from collections.abc import Sequence

from myrm_agent_harness.agent.skills.mcp.doc_rendering import clean_markdown, truncate_to_sentence
from myrm_agent_harness.agent.skills.mcp.tool_like import ToolLike


def resolve_description(
    user_description: str,
    instructions: str | None,
    tools: Sequence[ToolLike],
    server_name: str,
    kind: str = "MCP",
) -> str:
    """Resolve skill description with 3-tier priority.

    Priority: user_description > instructions > auto-generated from tools.
    """
    # Whitespace-only descriptions are "absent", not empty output: returning "" would
    # erase the L1 capability line and make the skill undiscoverable.
    if user_description and user_description.strip():
        return user_description.strip()

    if instructions and instructions.strip():
        return truncate_to_sentence(clean_markdown(instructions), max_len=200)

    # The catalog's routing_rules already say when to select a skill; repeating an
    # imperative in every server's line contradicts "ask the user when several apply".
    return build_description_from_tools(tools, server_name, kind).rstrip("。.")


def build_description_from_tools(tools: Sequence[ToolLike], server_name: str, kind: str = "MCP") -> str:
    """Build a concise description from tool descriptions (for metadata); *kind* names what serves the tools."""
    functions: list[str] = []
    for tool in tools:
        desc = getattr(tool, "description", "")
        if not desc or not desc.strip():
            continue
        short = truncate_to_sentence(clean_markdown(desc), max_len=80)
        if short:
            functions.append(short.rstrip("。."))

    if not functions:
        display = server_name.replace("_", " ").replace("-", " ").title()
        return f"{display} ({len(tools)} tools available)"

    joined = "; ".join(functions[:3])
    suffix = f" and {len(functions) - 3} more" if len(functions) > 3 else ""
    return f"{kind} {server_name}: {joined}{suffix}"
