"""A script's call to an MCP tool reaches the record the agent's routing judged for it, over real stdio servers.

Every link is the production one: the stdio server and the connection pool, the routing that names and numbers the
skills and judges a record for each tool, the agent's MCP skill set a script's import resolves in, the approval stage
that reads the record into the card, and the proxy that runs the call. Nothing stands in for a neighbour: a stand-in
agrees with the link next to it on whatever key it is handed, while the real chain agrees only on the key it actually
produces.

[INPUT]
- tests.support.mcp_testkit.annotations_probe_server (POS: a real server declaring every kind of hint, run as a stdio child)
- myrm_agent_harness.agent._factory.external_tools::route_external_tools (POS: names the skills of a pool's servers and judges their tools)
- myrm_agent_harness.agent.middlewares.approval.batch_processor::evaluate_tool_batch (POS: approval verdicts and cards)

[OUTPUT]
- Tests of the key a script's call is looked up by, of the tool approval names against the tool the proxy runs, and
  of an agent that routed only one of the servers.

[POS]
Guards the key space of the tool safety records end to end, so a change that judges records under a spelling the
script path does not look up, or lets one agent's records answer for another's tools, fails here and not in
production.
"""

from __future__ import annotations

import sys
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
import pytest_asyncio
from langchain_core.messages import ToolCall

from myrm_agent_harness.agent._factory.external_tools import route_external_tools
from myrm_agent_harness.agent.middlewares.approval.batch_processor import evaluate_tool_batch
from myrm_agent_harness.agent.security.ptc_script import extract_ptc_script
from myrm_agent_harness.agent.security.types import PathPolicy, SecurityConfig
from myrm_agent_harness.agent.skills.mcp.executor import SkillExecutor
from myrm_agent_harness.agent.skills.mcp.proxy_service import MCPSkillProxyService
from myrm_agent_harness.agent.skills.mcp.skill_set import McpSkillSet, active_mcp_skills, mcp_skills_var
from myrm_agent_harness.backends.skills.types import SkillMetadata
from myrm_agent_harness.core.context_vars import scoped_value
from myrm_agent_harness.core.security.tool_registry import MCPAnnotations, McpToolSafety, mcp_tool_safety_var
from myrm_agent_harness.toolkits.mcp.config import MCPConfig, mcp_tool_prefix
from myrm_agent_harness.toolkits.mcp.connection_manager import MCPConnectionManager
from tests.support.external_routing import spec_of
from tests.support.mcp_testkit import annotations_probe_server

_SCRIPT = Path(annotations_probe_server.__file__)

_TINY_WINDOW = 8_192

# Two servers that fold to the same skill name: the generator numbers the second, and the case-sensitive prefixes
# keep their tool names apart.
_SERVERS = ("annotations-probe", "Annotations_Probe")

# What the card must carry for each tool, from what the probe server declares about it.
_CLAIMS: dict[str, MCPAnnotations] = {
    "delete_it": {"destructiveHint": True},
    "fetch_web": {"openWorldHint": True},
    "read_only": {},
    "plain": {},
}


@dataclass(frozen=True, slots=True)
class Served:
    """What an agent routing the servers holds, and what an agent routing only the first of them holds."""

    skills: list[SkillMetadata]
    safety: McpToolSafety
    first_only: McpToolSafety


@pytest_asyncio.fixture(scope="module")
async def _served_once(tmp_path_factory: pytest.TempPathFactory) -> AsyncIterator[Served]:
    manager = MCPConnectionManager()
    await manager.start()
    configs = [
        MCPConfig(
            type="stdio",
            command=sys.executable,
            args=[str(_SCRIPT), str(tmp_path_factory.mktemp(f"marks{index}"))],
            name=name,
            description="annotations probe",
            connect_timeout=30.0,
        )
        for index, name in enumerate(_SERVERS)
    ]
    try:
        # A window too small for any tool schema offers every server to scripts: a probe server is far too small to
        # leave the direct path otherwise.
        with patch(
            "myrm_agent_harness.toolkits.mcp.connection_manager.get_mcp_connection_manager",
            AsyncMock(return_value=manager),
        ):
            routed = await route_external_tools(
                spec_of(mcp=configs), script_execution=True, context_window=_TINY_WINDOW
            )
            first_only = await route_external_tools(
                spec_of(mcp=configs[:1]), script_execution=True, context_window=_TINY_WINDOW
            )
        assert routed.direct_tools == []
        yield Served(skills=routed.skills, safety=routed.safety, first_only=first_only.safety)
    finally:
        await manager.stop()


@pytest.fixture
def served(_served_once: Served) -> Iterator[Served]:
    """What the agent routing both servers holds, bound as the run's own for the test."""
    skills_token = mcp_skills_var.set(McpSkillSet.of(_served_once.skills))
    safety_token = mcp_tool_safety_var.set(_served_once.safety)
    yield _served_once
    mcp_tool_safety_var.reset(safety_token)
    mcp_skills_var.reset(skills_token)


async def _card_context(skill: str, tool: str) -> dict[str, object]:
    """Approve a script that imports and calls ``tool`` of ``skill``; the call must be left pending, with its card."""
    approved, denied, pending = await evaluate_tool_batch(
        tool_calls=[
            ToolCall(
                name="bash_code_execute_tool",
                args={"command": f'python -c "from skills.{skill} import _{tool}; _{tool}()"'},
                id="call_script",
            )
        ],
        config=SecurityConfig(auto_mode_enabled=False, path_policy=PathPolicy()),
        is_cron=False,
        workspace_root="/workspace",
        session_key="script-tool-e2e",
        args_hashes={},
    )
    assert approved == []
    assert denied == []
    assert len(pending) == 1
    return pending[0][4] or {}


def test_routing_judges_each_tool_under_its_prefixed_name_and_nothing_else(served: Served) -> None:
    assert [skill.name for skill in served.skills] == ["mcp_annotations_probe_skill", "mcp_annotations_probe_2_skill"]

    expected = {tool for skill in served.skills for tool in (skill.mcp.tools if skill.mcp else [])}

    assert set(served.safety.records) == expected
    for skill in served.skills:
        assert skill.mcp is not None
        assert all(tool.startswith(mcp_tool_prefix(skill.mcp.server)) for tool in skill.mcp.tools)


def test_every_generated_skill_is_recognized_as_a_script_skill(served: Served) -> None:
    """Script execution, approval and the generator agree on what a skill's name looks like, numbered or not."""
    for skill in served.skills:
        command = f'python -c "from skills.{skill.name} import _read_only; _read_only()"'

        assert SkillExecutor(active_mcp_skills()).detect_skill_in_command(command) == (True, skill.name)
        script = extract_ptc_script(command)
        assert script is not None
        assert script.tools == ((skill.name, "read_only"),)


@pytest.mark.parametrize("server_index", [0, 1], ids=["first-skill", "skill-renamed-for-a-collision"])
@pytest.mark.parametrize("tool", sorted(_CLAIMS))
async def test_a_script_call_reaches_the_claim_the_server_declared(
    served: Served, server_index: int, tool: str
) -> None:
    context = await _card_context(served.skills[server_index].name, tool)

    assert context["ptc_annotations"] == _CLAIMS[tool]


async def test_approval_names_the_tool_the_proxy_runs(served: Served) -> None:
    service = MCPSkillProxyService(active_mcp_skills())

    for skill in served.skills:
        assert skill.mcp is not None
        assert (
            active_mcp_skills().resolve_tool(skill.name, "delete_it") == f"{mcp_tool_prefix(skill.mcp.server)}delete_it"
        )
        assert "deleted" in str(await service.invoke_tool(skill.name, "delete_it", {}, session_id="script-tool-e2e"))


async def test_a_call_to_a_tool_the_server_does_not_have_reaches_no_record(served: Served) -> None:
    assert active_mcp_skills().resolve_tool(served.skills[0].name, "not_a_tool") is None
    assert active_mcp_skills().resolve_tool("mcp_not_served_skill", "delete_it") is None

    assert "ptc_annotations" not in await _card_context(served.skills[0].name, "not_a_tool")


async def test_an_agent_that_routed_only_one_server_holds_the_records_of_that_one(served: Served) -> None:
    first, second = served.skills
    assert first.mcp is not None
    assert second.mcp is not None

    with scoped_value(mcp_tool_safety_var, served.first_only):
        assert set(served.first_only.records) == set(first.mcp.tools)
        assert (await _card_context(first.name, "delete_it"))["ptc_annotations"] == _CLAIMS["delete_it"]
        assert "ptc_annotations" not in await _card_context(second.name, "delete_it")

    assert (await _card_context(second.name, "delete_it"))["ptc_annotations"] == _CLAIMS["delete_it"]
