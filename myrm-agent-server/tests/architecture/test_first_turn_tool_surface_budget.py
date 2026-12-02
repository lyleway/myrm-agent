"""Architecture gate: the tools of the search surface on the first turn, and what their definitions cost.

A fast turn is a one-shot answer run. Whatever the saved profile lists, ``resolve_tool_surface`` mounts no built-in
toggle and grants only read-only file access over spill files and uploads, so the model receives three tools: that file
read, web fetch and web search. This gate builds the list the way a run does and pins two things: which tools the
model receives (a shell or a write tool joining the surface shows here first), and what their definitions cost, which
is name, description and parameter schema counted by ``estimate_tools_schema_tokens``. The web search toggle alone is
pinned exactly by ``tests/services/agent/test_builtin_tool_wire_cost.py``; the file read and web fetch tools belong to
no toggle, so this is the only place that bounds them for the search surface.

``test_first_turn_static_prompt_budget.py`` caps ``messages[0]`` of the same surface; together they bound what a search
turn sends before the user's words. Each cap is a fixed ceiling 5% above the current size, rounded up. A change that
adds text past it must raise the cap in the same PR and say why, so the first turn cannot grow unnoticed.
"""

from __future__ import annotations

import re
from unittest.mock import AsyncMock

import pytest
from langchain_core.tools import BaseTool
from myrm_agent_harness.agent.skill_agent import SkillAgent
from myrm_agent_harness.agent.types import AgentRuntimeConfig
from myrm_agent_harness.toolkits import create_web_fetch_tool, create_web_search_tool
from myrm_agent_harness.toolkits.web_search import SearchServiceConfig
from myrm_agent_harness.utils.token_estimation import estimate_tools_schema_tokens

from app.services.agent.params.conversion import ConfigSources, ProfileContext, resolve_tool_surface
from app.services.agent.params.models import AgentRequest

_SEARCH_SURFACE_TOOLS = frozenset({"file_read_tool", "web_fetch_tool", "web_search_tool"})

# Measured 1,895 (en) and 2,050 (zh-CN) tokens: file_read_tool 336 / 344, web_fetch_tool 198 / 203 and
# web_search_tool 1,361 / 1,503 with the Tavily placeholder below. Cap = measured * 1.05 rounded up.
_TOOL_TOKEN_CAPS: dict[str, int] = {"en": 1990, "zh-CN": 2153}

_CJK = re.compile("[\u4e00-\u9fff]")


async def _search_surface_tools(locale: str, search_depth: str) -> list[BaseTool]:
    """The tool list a search turn hands the model: the surface's mount decision applied to the agent's own build."""
    search_cfg = SearchServiceConfig(search_service="tavily", api_key="measurement-placeholder")
    # The search service is already resolved, so surface resolution reloads no configuration.
    sources = ConfigSources(
        search_cfg=search_cfg, search_is_user_configured=True, embedding_cfg=None, reranker_cfg=None, mcp_configs=None
    )
    request = AgentRequest(
        message_id="m-1", chat_id="c-1", query="Latest Python release?", action_mode="fast", search_depth=search_depth
    )
    # The saved profile lists toggles on purpose: the surface must ignore every one of them.
    profile = ProfileContext(enabled_builtin_tools=["code_execute", "browser", "cron", "planning"])
    surface = await resolve_tool_surface(request, profile, sources)
    assert surface.is_fast
    assert surface.search_depth == search_depth

    flags = surface.tool_flags
    agent = SkillAgent(
        llm=AsyncMock(),
        tools=[
            create_web_search_tool(search_cfg, description_locale=locale),
            create_web_fetch_tool(description_locale=locale),
        ],
        config=AgentRuntimeConfig(prompt_locale=locale),
        file_access_mode=flags["file_access_mode"],
        enable_shell_tools=flags["enable_shell_tools"],
        enable_planning=flags["enable_planning"],
    )
    agent.skill_backend = AsyncMock()
    agent.skill_backend.list_skills.return_value = []
    return await agent._build_tools()


@pytest.mark.parametrize("search_depth", ["normal", "deep"])
@pytest.mark.parametrize("locale", sorted(_TOOL_TOKEN_CAPS))
async def test_search_surface_tools_and_their_cost(locale: str, search_depth: str) -> None:
    tools = await _search_surface_tools(locale, search_depth)

    assert {tool.name for tool in tools} == _SEARCH_SURFACE_TOOLS
    tokens = estimate_tools_schema_tokens(tools)
    cap = _TOOL_TOKEN_CAPS[locale]
    assert tokens <= cap, (
        f"the {search_depth} search surface for {locale} sends {tokens} tokens of tool definitions, over the {cap} cap; "
        "trim the added text, or raise the cap in this PR and explain the cost and benefit"
    )


@pytest.mark.parametrize("locale", sorted(_TOOL_TOKEN_CAPS))
async def test_descriptions_follow_the_locale(locale: str) -> None:
    """A cap measured on the wrong language would pass for the wrong reason."""
    tools = await _search_surface_tools(locale, "normal")

    assert any(_CJK.search(tool.description) for tool in tools) == (locale == "zh-CN")
