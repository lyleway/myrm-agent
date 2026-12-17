"""The script a bash call runs, as the approval stages read it.

[INPUT]
- agent.security.ptc_script::PtcScript, PTCArgumentValue, extract_ptc_script (POS: static reading of a pure PTC script)
- agent.security.command_rules::command_text (POS: the one field of a command-bearing tool's input that the tool runs)
- agent.security.tool_registry::resolve_permission_type / active_mcp_tool_safety (POS: tool safety registry, and the MCP tool records of the running agent)
- agent.skills.mcp.skill_set::active_mcp_skills (POS: the skills of the run in progress, in which a script's skill import pair becomes the tool's prefixed name, the set the proxy that runs the call resolves in)
- core.security.spend_governance::is_financial_or_spend_tool (POS: what marks a call as a payment or transfer)
- toolkits.code_execution.code_detector::runs_as_python (POS: whether the bash tool runs a command as Python or as shell)
- toolkits.mcp.annotations::merge_claims (POS: the single place a server's self-reported hints turn into host behavior)

[OUTPUT]
- ScriptReading: the tools a script reaches, the arguments of its call sites, what each server claims about its tool and what the arguments mean to the gates.
- read_script: read the script a call carries; ``None`` unless it is a pure PTC script.
- is_spending_call: whether a call, or the script it carries, pays.
- approve_script_run: record that a person approved the script a call runs.

[POS]
A script is approved before it runs, one decision for every tool call its code makes. The stages that decide it (policy,
allowlist, re-gating, reviewer, card, YOLO, cron) read the script once through this module, so each of them judges the
same set of tools: a payment anywhere in the script is the script's, however many other calls it makes.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING

from myrm_agent_harness.core.security.spend_governance import is_financial_or_spend_tool

if TYPE_CHECKING:
    from langchain_core.messages import ToolCall

    from myrm_agent_harness.agent.security.ptc_script import PtcScript
    from myrm_agent_harness.core.security.tool_registry.ptc_safety import MCPAnnotations

_BASH_TOOL = "bash_code_execute_tool"


@dataclass(frozen=True, slots=True)
class ScriptReading:
    """A pure script and what the gates need to know about it.

    ``tools`` are the prefixed names of every tool the script's imports reach that a skill answers to; ``unserved`` are
    the ``skill.function`` names of the imports no skill answers to (the call cannot run, but what it names is still
    judged); ``sites`` are its call sites with their literal arguments, each under one of those names;
    ``tool_claims`` holds what the server of each tool claims about it, for the tools the agent holds a record of.
    """

    script: PtcScript
    tools: tuple[str, ...]
    unserved: tuple[str, ...]
    sites: tuple[tuple[str, dict[str, object]], ...]
    allowlist_name: str
    tool_claims: Mapping[str, MCPAnnotations]
    spend_arguments: dict[str, object] | None

    @property
    def claims(self) -> MCPAnnotations | None:
        """What the servers claim about the tools, merged; ``None`` when no tool of the script has a record."""
        from myrm_agent_harness.toolkits.mcp.annotations import merge_claims

        return merge_claims(self.tool_claims.values()) if self.tool_claims else None

    @property
    def spends(self) -> bool:
        return self.spend_arguments is not None


def read_script(tool_name: str, tool_input: dict[str, object]) -> ScriptReading | None:
    """The pure PTC script a bash call runs as Python, or ``None``.

    Only a command the bash tool runs as Python reaches an IPC server; a command a shell reads makes no MCP call.
    """
    if tool_name != _BASH_TOOL:
        return None
    from myrm_agent_harness.agent.security.command_rules import command_text
    from myrm_agent_harness.agent.security.ptc_script import extract_ptc_script
    from myrm_agent_harness.agent.security.tool_registry import active_mcp_tool_safety, resolve_permission_type
    from myrm_agent_harness.agent.skills.mcp.skill_set import active_mcp_skills
    from myrm_agent_harness.toolkits.code_execution.code_detector import runs_as_python

    command = command_text(resolve_permission_type(tool_name, tool_input), tool_input)
    if not runs_as_python(command, run_in_background=bool(tool_input.get("run_in_background"))):
        return None
    skills = active_mcp_skills()
    script = extract_ptc_script(command, skills.exports)
    if script is None:
        return None

    resolved = skills.resolve_tools(script.tools)
    # What the servers claim about each tool; a tool the agent holds no record of has no entry.
    records = active_mcp_tool_safety()
    tool_claims = {tool: recorded[1] for tool in resolved.values() if (recorded := records.get(tool)) is not None}

    # A pair no skill answers to is named by its import: the call cannot run, but what it names is still judged.
    names = {pair: resolved.get(pair, f"{pair[0]}.{pair[1]}") for pair in script.tools}
    sites: tuple[tuple[str, dict[str, object]], ...] = tuple(
        (names[(call.skill_name, call.function_name)], {**call.arguments}) for call in script.calls
    )
    # A tool reached without a call site (called through a variable) is judged by its name alone.
    judged: tuple[tuple[str, dict[str, object]], ...] = (*sites, *((name, {}) for name in names.values()))
    spend_arguments = next(
        (arguments for tool, arguments in judged if is_financial_or_spend_tool(tool, arguments)), None
    )
    return ScriptReading(
        script=script,
        tools=tuple(sorted(set(resolved.values()))),
        unserved=tuple(sorted(name for pair, name in names.items() if pair not in resolved)),
        sites=sites,
        allowlist_name="ptc:" + "+".join(f"{skill}.{function}" for skill, function in script.tools),
        tool_claims=tool_claims,
        spend_arguments=spend_arguments,
    )


def is_spending_call(tool_name: str, tool_input: dict[str, object], script: ScriptReading | None) -> bool:
    """Whether the call is a payment, or the script it carries makes one."""
    return (script is not None and script.spends) or is_financial_or_spend_tool(tool_name, tool_input)


def approve_script_run(tool_call: ToolCall) -> None:
    """Record that a person approved the script *tool_call* runs; a no-op for a call that runs no pure PTC script.

    Only a person's approval is recorded: the allowlist, YOLO mode and the reviewer lift no payment of a script.
    """
    from myrm_agent_harness.core.context_vars import approve_script_call

    if read_script(tool_call.get("name", ""), tool_call.get("args", {})) is not None:
        approve_script_call(tool_call.get("id") or "")
