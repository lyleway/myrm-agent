"""The MCP skills and tool records a run is bound to, as the tool calls of the shipped graph see them.

[INPUT]
- myrm_agent_harness.agent.skills.mcp.skill_set (POS: the per-agent snapshot of MCP skills and its run binding)
- myrm_agent_harness.core.security.tool_registry (POS: the per-agent snapshot of MCP tool records and its run binding)
- myrm_agent_harness.agent._internals._agent_helpers::bind_run_mcp (POS: how a run binds both at its entry)
- tests.support.shipped_graph (POS: the shipped middleware stack compiled around given tools over a scripted model)

[OUTPUT]
- Tests that a run's binding reaches every tool call, including calls LangGraph runs together in copies of the context.

[POS]
The approval stages and the schedulers read the skills and records a run was started with from context variables
instead of receiving them. LangGraph runs each tool call in a copy of the context, so a value set before the graph
starts is visible in every call while a value set inside one call is dropped with the copy. A run therefore has to bind
its snapshots at its entry; this is the shipped graph's evidence that the entry is early enough.
"""

from __future__ import annotations

import asyncio
import contextvars
from pathlib import Path

import pytest
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.tools import tool

from myrm_agent_harness.agent._internals._agent_helpers import bind_run_mcp
from myrm_agent_harness.agent.security.tool_registry import TOOL_SAFETY_METADATA, SafetyMetadata
from myrm_agent_harness.agent.skills.mcp.skill_set import McpSkillSet, active_mcp_skills
from myrm_agent_harness.backends.skills.types import MCPSkillData, SkillMetadata
from myrm_agent_harness.core.security.tool_registry import McpToolSafety, active_mcp_tool_safety
from tests.support.shipped_graph import shipped_agent, shipped_session

_SAFE_TO_RUN_TOGETHER = SafetyMetadata(is_read_only=True, is_concurrent_safe=True)
_CALLS_PER_TURN = 3
_seen: list[tuple[McpSkillSet, McpToolSafety]] = []


@tool
async def probe_skills(tag: str) -> str:
    """Report the MCP skills and tool records the run is bound to."""
    _seen.append((active_mcp_skills(), active_mcp_tool_safety()))
    return f"seen {tag}"


def _skills(name: str) -> McpSkillSet:
    skill = SkillMetadata(
        name=name,
        description="probe",
        mcp=MCPSkillData(server=name, tools=["read"], config=[{"name": name, "type": "stdio", "command": "echo"}]),
    )
    return McpSkillSet.of([skill])


def _records(tool_name: str) -> McpToolSafety:
    return McpToolSafety.of({tool_name: (SafetyMetadata(is_concurrent_safe=True), {})})


def _run_seen_by_the_tool_calls(
    monkeypatch: pytest.MonkeyPatch, workspace: Path, skills: McpSkillSet, safety: McpToolSafety
) -> list[tuple[McpSkillSet, McpToolSafety]]:
    """What each tool call of a two-turn run sees, the run having bound both snapshots before the graph started."""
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
        bind_run_mcp(skills, safety)
        with shipped_session(workspace):
            await agent.ainvoke({"messages": [HumanMessage(content="go")]}, {"recursion_limit": 100})

    contextvars.Context().run(asyncio.run, run())
    return list(_seen)


def test_every_tool_call_of_a_run_sees_the_snapshots_the_run_was_bound_to(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    skills, safety = _skills("mcp_a"), _records("mcp__a__read")

    seen = _run_seen_by_the_tool_calls(monkeypatch, tmp_path, skills, safety)

    assert len(seen) == 2 * _CALLS_PER_TURN
    assert all(seen_skills is skills and seen_safety is safety for seen_skills, seen_safety in seen)


def test_the_snapshots_of_one_run_do_not_reach_the_next_run_of_another_agent(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    first = (_skills("mcp_a"), _records("mcp__a__read"))
    second = (_skills("mcp_b"), _records("mcp__b__read"))

    seen_first = _run_seen_by_the_tool_calls(monkeypatch, tmp_path, *first)
    seen_second = _run_seen_by_the_tool_calls(monkeypatch, tmp_path, *second)

    assert {(id(skills), id(safety)) for skills, safety in seen_first} == {(id(first[0]), id(first[1]))}
    assert {(id(skills), id(safety)) for skills, safety in seen_second} == {(id(second[0]), id(second[1]))}
