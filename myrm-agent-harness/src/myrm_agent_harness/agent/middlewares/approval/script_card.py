"""What an approval card shows of the script a bash call runs.

[INPUT]
- script_reading::ScriptReading (POS: the script a bash call runs, as the approval stages read it)
- agent.security.path_floor::MCP_EXTRA_PATH_KEYS (POS: the argument keys an MCP tool takes a path under beyond the file tools' own)
- agent.security.ptc_script::MAX_TOOL_CALL_SITES (POS: how many call sites of a script are read one by one)
- core.security.spend_governance::is_financial_or_spend_tool (POS: what marks a call as a payment or transfer)
- core.security.tool_registry.file_args::typed_file_args, names_host_file (POS: the host files a tool call names)
- toolkits.mcp.annotations::claim_risk (POS: the single place a server's self-reported hints turn into host behavior)

[OUTPUT]
- script_card_context: the card fields of a script: its tool-set name, what the servers claim about its tools, and its trace.
- script_trace: the structured summary of a script, tool by tool, riskiest first.

[POS]
The one place a script becomes card fields: the policy stage and the YOLO stage both build a script's card context here,
so a card reads the same whichever stage held the call. The trace is a preview read from the script's text before it
runs: the tools it names with their call counts, what each server claims about its tool, whether the tool is a payment,
and the host files the literal arguments of its calls name. It spares a person reading code, and replaces nothing: the
IPC server judges the calls the script really makes.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Final

from myrm_agent_harness.agent.security.path_floor import MCP_EXTRA_PATH_KEYS
from myrm_agent_harness.agent.security.ptc_script import MAX_TOOL_CALL_SITES
from myrm_agent_harness.core.security.spend_governance import is_financial_or_spend_tool
from myrm_agent_harness.core.security.tool_registry.file_args import names_host_file, typed_file_args

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

    from myrm_agent_harness.agent.middlewares.approval.script_reading import ScriptReading
    from myrm_agent_harness.core.security.tool_registry.ptc_safety import MCPAnnotations

# What one card lists of a script; the rest is counted (``toolCount``) and flagged (``truncated``), never silently dropped.
_MAX_TOOLS: Final = 20
_MAX_PATHS_PER_TOOL: Final = 8
_MAX_PATH_CHARS: Final = 260

# Worst first. A payment is the host's own reading of a tool; the other two are what its server claims.
_RISKS: Final = ("spend", "destructive", "openWorld", "none")


@dataclass(slots=True)
class _ToolSummary:
    calls: int = 0
    spends: bool = False
    paths: dict[str, None] = field(default_factory=dict)  # an insertion-ordered set


def script_card_context(script: ScriptReading) -> dict[str, object]:
    """The card fields of a script.

    ``ptc_tool_name_full`` names the tool set the card asks about and the allowlist keys on, ``ptc_annotations`` is what
    the servers claim, merged (absent when no tool of the script has a record), and ``ptc_trace`` is its trace.
    """
    context: dict[str, object] = {"ptc_tool_name_full": script.allowlist_name, "ptc_trace": script_trace(script)}
    claims = script.claims
    if claims is not None:
        context["ptc_annotations"] = claims
    return context


def script_trace(script: ScriptReading) -> dict[str, object]:
    """The tools a script names, riskiest first, with what a person needs to know before approving all of them.

    ``tools`` lists at most ``_MAX_TOOLS`` entries, each with its prefixed name, the number of call sites that name it
    (``calls``), ``spends`` when the host reads the tool or one of its calls as a payment, ``claims`` when its server
    claims it is destructive or reaches the outside world, and ``paths``, the host files its literal arguments name.
    ``highestRisk`` is the worst over every tool of the script, listed or not. ``truncated`` says the summary is not
    the whole script: tools or paths were left out, a path was cut, or the script has more call sites than the
    reader keeps, so a count is a lower bound.
    """
    summaries = {name: _ToolSummary() for name in (*script.tools, *script.unserved)}
    truncated = len(script.sites) >= MAX_TOOL_CALL_SITES
    for tool, arguments in script.sites:
        summary = summaries[tool]
        summary.calls += 1
        summary.spends = summary.spends or is_financial_or_spend_tool(tool, arguments)
        for path in _host_paths(arguments):
            if len(path) > _MAX_PATH_CHARS:
                path, truncated = path[:_MAX_PATH_CHARS], True
            if path in summary.paths:
                continue
            if len(summary.paths) >= _MAX_PATHS_PER_TOOL:
                truncated = True
            else:
                summary.paths[path] = None
    # A tool reached without a call site (called through a variable) is judged by its name alone, as the gates do.
    for name, summary in summaries.items():
        summary.spends = summary.spends or is_financial_or_spend_tool(name, {})

    rows = sorted(
        ((_risk(name, summary, script.tool_claims), name, summary) for name, summary in summaries.items()),
        key=lambda row: (_RISKS.index(row[0]), -row[2].calls, row[1]),
    )
    return {
        "tools": [_tool_entry(name, summary, script.tool_claims) for _, name, summary in rows[:_MAX_TOOLS]],
        "toolCount": len(rows),
        "callCount": len(script.sites),
        "highestRisk": rows[0][0],
        "truncated": truncated or len(rows) > _MAX_TOOLS,
    }


def _host_paths(arguments: dict[str, object]) -> Iterator[str]:
    """The host files the literal arguments of a call name, as typed."""
    return (path for path in typed_file_args(arguments, extra_keys=MCP_EXTRA_PATH_KEYS) if names_host_file(path))


def _declared(claims: Mapping[str, MCPAnnotations], name: str) -> MCPAnnotations:
    return claims.get(name) or {}


def _risk(name: str, summary: _ToolSummary, claims: Mapping[str, MCPAnnotations]) -> str:
    from myrm_agent_harness.toolkits.mcp.annotations import claim_risk

    return "spend" if summary.spends else claim_risk(_declared(claims, name)) or "none"


def _tool_entry(name: str, summary: _ToolSummary, claims: Mapping[str, MCPAnnotations]) -> dict[str, object]:
    entry: dict[str, object] = {"tool": name, "calls": summary.calls}
    if summary.spends:
        entry["spends"] = True
    declared = {hint: True for hint, claimed in _declared(claims, name).items() if claimed}
    if declared:
        entry["claims"] = declared
    if summary.paths:
        entry["paths"] = list(summary.paths)
    return entry
