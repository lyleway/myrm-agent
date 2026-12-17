"""The MCP skills one agent can call from a script.

[INPUT]
- agent.skills.mcp.tool_name_utils::build_tool_name_map, resolve_mcp_tool_name (POS: single source of truth for MCP tool name matching)
- backends.skills.types::SkillMetadata (POS: skill metadata: frontmatter fields plus load-time computed state)

[OUTPUT]
- McpSkillSet: read-only name to MCP skill mapping; also answers which tool a script's ``from <skill> import <function>`` reaches and which names a star import of a skill binds.
- NO_MCP_SKILLS: the set of an agent that routes no MCP server through scripts.
- mcp_skills_var / active_mcp_skills: the set of the run in progress, which the approval stages read.

[POS]
What a script can import is a property of the agent that runs it: its servers, its tool filter, its credentials. The
set is built once, when the agent is assembled, and handed down by value (bash tool, executor, IPC server, proxy), so
two agents in one process, even with skills of the same name, can neither see nor replace each other's skills. The
approval stages sit away from that hand-off and read the same set from the run's context variable, so approval and
execution agree on which tool a call is.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from contextvars import ContextVar
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import TYPE_CHECKING

from myrm_agent_harness.agent.skills.mcp.tool_name_utils import build_tool_name_map, resolve_mcp_tool_name

if TYPE_CHECKING:
    from myrm_agent_harness.backends.skills.types import SkillMetadata


@dataclass(frozen=True, slots=True, eq=False)
class McpSkillSet:
    """The MCP skills of one agent, by skill name. Immutable: a skill is never added to or removed from a set."""

    skills: Mapping[str, SkillMetadata] = field(default_factory=lambda: MappingProxyType({}))

    @classmethod
    def of(cls, skills: Iterable[SkillMetadata]) -> McpSkillSet:
        """The MCP skills among *skills*; a later skill of the same name replaces an earlier one."""
        return cls(MappingProxyType({skill.name: skill for skill in skills if skill.mcp is not None}))

    def get(self, name: str) -> SkillMetadata | None:
        """The MCP skill called *name*, or ``None``."""
        return self.skills.get(name)

    def exports(self, skill_name: str) -> tuple[str, ...] | None:
        """The Python names a star import of *skill_name* binds; ``None`` when no served skill with tools is called that.

        The generated client's module ``__all__`` and the approval reader's expansion of a star import both come from
        here, so a name a script binds at run time is a name the reader follows.
        """
        skill = self.skills.get(skill_name)
        if skill is None or skill.mcp is None or not skill.mcp.tools:
            return None
        return tuple(build_tool_name_map(skill.mcp.tools).values())

    def resolve_tool(self, skill_name: str, function_name: str) -> str | None:
        """The prefixed tool name a script's call reaches; ``None`` when the skill or the function is unknown."""
        skill = self.skills.get(skill_name)
        if skill is None or skill.mcp is None:
            return None
        return resolve_mcp_tool_name(function_name, skill.mcp.tools)

    def resolve_tools(self, pairs: Iterable[tuple[str, str]]) -> dict[tuple[str, str], str]:
        """The prefixed tool name of each ``(skill, function)`` pair a skill answers to; pairs that reach no tool are dropped."""
        return {pair: tool for pair in pairs if (tool := self.resolve_tool(*pair)) is not None}


NO_MCP_SKILLS = McpSkillSet()

mcp_skills_var: ContextVar[McpSkillSet] = ContextVar("mcp_skills", default=NO_MCP_SKILLS)


def active_mcp_skills() -> McpSkillSet:
    """The MCP skills of the run in progress; the empty set outside a run."""
    return mcp_skills_var.get()
