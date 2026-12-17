"""An MCP tool as a script reaches it, with the record the agent's routing judged for it.

The approval stage reads a script's ``from skills.<skill> import <function>`` through the run's MCP skill set and the
run's tool records, so a test that holds both through the production functions fails when the two stop agreeing on
which tool a call is; a test that patches the lookup seam never would.

[INPUT]
- myrm_agent_harness.agent.skills.mcp.skill_set::McpSkillSet, active_mcp_skills, mcp_skills_var (POS: the MCP skills of the run in progress)
- tests.support.mcp_tool_safety::bound_tool_record (POS: bind the record of one tool for a block)
- myrm_agent_harness.toolkits.mcp.config::mcp_tool_prefix (POS: how a server's tool names are prefixed)

[OUTPUT]
- connected_script_tool: serve one tool of one server under a skill name, with its record bound
- served_skill: serve several tools of one server under one skill name, each with a plain record (the skill a star import binds from)
- served_tools: serve several tools at once, each with a plain record and the claims its server makes
- script_calling: the one-call script a model writes to reach a tool, as the bash tool receives it
- script_of: a pure script that makes the given calls in order, as plain source
- Call: one call of a script (skill, function, literal keyword arguments)

[POS]
Pytest-only helper of the tests of PTC calls (approval stage, IPC server). A test that builds a ``CallerScope`` inside a
``connected_script_tool`` block hands it ``active_mcp_skills()``: the skills served so far in the block.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from types import MappingProxyType

from myrm_agent_harness.agent.skills.mcp.skill_set import McpSkillSet, active_mcp_skills, mcp_skills_var
from myrm_agent_harness.backends.skills.types import MCPSkillData, SkillMetadata
from myrm_agent_harness.core.security.tool_registry import MCPAnnotations, SafetyMetadata
from myrm_agent_harness.toolkits.mcp.config import mcp_tool_prefix
from tests.support.mcp_tool_safety import bound_tool_record

# The server's launch command: the proxy accepts the skill, and a call that got as far as starting the server would
# fail to start it instead of running anything.
_NO_SUCH_PROGRAM = "/nonexistent/mcp-server"


def mcp_skill(skill_name: str, server: str, tools: list[str]) -> SkillMetadata:
    """An MCP skill of ``server`` that names ``tools`` (prefixed names), launching a program that does not exist."""
    return SkillMetadata(
        name=skill_name,
        description="demo",
        mcp=MCPSkillData(server=server, tools=tools, config=[{"name": server, "command": _NO_SUCH_PROGRAM}]),
    )


@contextmanager
def connected_script_tool(
    skill_name: str, server: str, tool: str, record: SafetyMetadata, claims: MCPAnnotations
) -> Iterator[str]:
    """Serve ``tool`` of ``server`` under ``skill_name`` with ``record`` bound, and yield its prefixed name.

    The skill and the record join the run's skills and tool records for the block; leaving it restores what the
    block found.
    """
    tool_name = f"{mcp_tool_prefix(server)}{tool}"
    served = McpSkillSet(
        MappingProxyType({**active_mcp_skills().skills, skill_name: mcp_skill(skill_name, server, [tool_name])})
    )
    token = mcp_skills_var.set(served)
    try:
        with bound_tool_record(tool_name, record, claims):
            yield tool_name
    finally:
        mcp_skills_var.reset(token)


# A tool that changes things and is safe to run beside others: what the servers of ``served_tools`` are judged as.
_PLAIN_RECORD = SafetyMetadata(is_read_only=False, is_concurrent_safe=True)


@contextmanager
def served_skill(skill_name: str, server: str, tools: tuple[str, ...]) -> Iterator[None]:
    """Serve all of ``tools`` of ``server`` under the one ``skill_name`` for the block, each with a plain record.

    ``connected_script_tool`` serves one tool per skill name (a second call under the same name replaces the first);
    a star import binds every tool of a skill, so a test of it needs the skill whole.
    """
    prefixed = [f"{mcp_tool_prefix(server)}{tool}" for tool in tools]
    served = McpSkillSet(
        MappingProxyType({**active_mcp_skills().skills, skill_name: mcp_skill(skill_name, server, prefixed)})
    )
    token = mcp_skills_var.set(served)
    try:
        with ExitStack() as stack:
            for tool in prefixed:
                stack.enter_context(bound_tool_record(tool, _PLAIN_RECORD, {}))
            yield
    finally:
        mcp_skills_var.reset(token)


Call = tuple[str, str, dict[str, object]]
"""One call of a script: the skill, the function and the keyword arguments written as literals."""


@contextmanager
def served_tools(*tools: tuple[str, str, str, MCPAnnotations]) -> Iterator[None]:
    """Serve each ``(skill, server, tool, claims)`` for the block, the way ``connected_script_tool`` serves one."""
    with ExitStack() as stack:
        for skill, server, tool, claims in tools:
            stack.enter_context(connected_script_tool(skill, server, tool, _PLAIN_RECORD, claims))
        yield


def script_calling(skill_name: str, function: str, **arguments: object) -> str:
    """A one-call script as the model writes it: ``python -c`` importing the skill and calling its tool."""
    call = ", ".join(f"{key}={value!r}" for key, value in arguments.items())
    return f'python -c "from skills.{skill_name} import _{function}; _{function}({call})"'


def script_of(*calls: Call, imported: tuple[tuple[str, str], ...] = ()) -> str:
    """A pure script that imports every function it names (and each ``imported`` pair) and makes each call once, in order.

    One function name belongs to one skill: a script that imports the same name from two skills binds it twice and is
    not read.
    """
    pairs = dict.fromkeys([*((skill, function) for skill, function, _ in calls), *imported])
    imports = [f"from skills.{skill} import _{function}" for skill, function in pairs]
    body = [
        f"_{function}({', '.join(f'{key}={value!r}' for key, value in arguments.items())})"
        for _skill, function, arguments in calls
    ]
    return "\n".join([*imports, *body]) + "\n"
