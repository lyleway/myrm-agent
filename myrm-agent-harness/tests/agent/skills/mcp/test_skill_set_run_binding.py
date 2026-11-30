"""The MCP skills a run is bound to, as the tool calls of the shipped graph see them.

[INPUT]
- myrm_agent_harness.agent.skills.mcp.skill_set (POS: the per-agent snapshot of MCP skills and its run binding)
- tests.support.shipped_graph (POS: the shipped middleware stack compiled around given tools over a scripted model)

[OUTPUT]
- Tests that a run's binding reaches every tool call, including calls LangGraph runs together in copies of the context.

[POS]
The approval stages read the set a run was started with from a context variable instead of receiving it. LangGraph runs
each tool call in a copy of the context, so a value set before the graph starts is visible in every call while a value
set inside one call is dropped with the copy. A run therefore has to bind its set at its entry; this is the shipped
graph's evidence that the entry is early enough.
"""

from __future__ import annotations

import asyncio
import contextvars
from pathlib import Path

import pytest
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.tools import tool

from myrm_agent_harness.agent.security.tool_registry import TOOL_SAFETY_METADATA, SafetyMetadata
from myrm_agent_harness.agent.skills.mcp.skill_set import McpSkillSet, active_mcp_skills, mcp_skills_var
from myrm_agent_harness.backends.skills.types import MCPSkillData, SkillMetadata
from tests.support.shipped_graph import shipped_agent, shipped_session

_SAFE_TO_RUN_TOGETHER = SafetyMetadata(is_read_only=True, is_concurrent_safe=True)
_CALLS_PER_TURN = 3
_seen: list[McpSkillSet] = []


@tool
async def probe_skills(tag: str) -> str:
    """Report the MCP skills the run is bound to."""
    _seen.append(active_mcp_skills())
    return f"seen {tag}"


def _skills(name: str) -> McpSkillSet:
    skill = SkillMetadata(
        name=name,
        description="probe",
        mcp=MCPSkillData(server=name, tools=["read"], config=[{"name": name, "type": "stdio", "command": "echo"}]),
    )
    return McpSkillSet.of([skill])


def _run_seen_by_the_tool_calls(
    monkeypatch: pytest.MonkeyPatch, workspace: Path, bound: McpSkillSet
) -> list[McpSkillSet]:
    """What each tool call of a two-turn run sees, the run having bound ``bound`` before the graph started."""
    monkeypatch.setitem(TOOL_SAFETY_METADATA, "probe_skills", _SAFE_TO_RUN_TOGETHER)
    _seen.clear()
    turns = [
        AIMessage(
            content="",
            tool_calls=[
                {"id": f"call-{turn}-{number}", "name": "probe_skills", "args": {"tag": f"{turn}-{number}"}}
                for number in range(_CALLS_PER_TURN)
            ],
        )
        for turn in range(2)
    ]
    _, agent = shipped_agent([*turns, AIMessage(content="done")], [probe_skills])

    async def run() -> None:
        mcp_skills_var.set(bound)
        with shipped_session(workspace):
            await agent.ainvoke({"messages": [HumanMessage(content="go")]}, {"recursion_limit": 100})

    contextvars.Context().run(asyncio.run, run())
    return list(_seen)


def test_every_tool_call_of_a_run_sees_the_set_the_run_was_bound_to(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    bound = _skills("mcp_a")

    seen = _run_seen_by_the_tool_calls(monkeypatch, tmp_path, bound)

    assert len(seen) == 2 * _CALLS_PER_TURN
    assert all(skills is bound for skills in seen)


def test_the_set_of_one_run_does_not_reach_the_next_run_of_another_agent(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    first, second = _skills("mcp_a"), _skills("mcp_b")

    seen_first = _run_seen_by_the_tool_calls(monkeypatch, tmp_path, first)
    seen_second = _run_seen_by_the_tool_calls(monkeypatch, tmp_path, second)

    assert {id(skills) for skills in seen_first} == {id(first)}
    assert {id(skills) for skills in seen_second} == {id(second)}
