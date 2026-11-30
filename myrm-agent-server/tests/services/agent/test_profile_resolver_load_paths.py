"""AgentProfileResolver loading from a stored agent: model kwargs, sandbox capability and failure handling."""

from __future__ import annotations

import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.services.agent.builtin_specs.builtin_tool_ids import InvalidBuiltinToolIdsError
from app.services.agent.profile.profile_resolver import AgentProfileResolver, ResolvedAgentProfile

_GET_AGENT = "app.services.agent.agent_service.AgentService.get_agent_by_id"


def _stored_agent(*, tools_allowed: list[str] | None = None, model_selection: object = None) -> SimpleNamespace:
    return SimpleNamespace(
        system_prompt="prompt",
        model="openai/gpt-4o",
        skills=[],
        skill_configs=None,
        max_iterations=10,
        memory_policy=None,
        tools_allowed=tools_allowed,
        model_selection=model_selection,
        metadata={},
    )


async def _load(agent: object) -> ResolvedAgentProfile | None:
    with patch(_GET_AGENT, new_callable=AsyncMock, return_value=agent):
        return await AgentProfileResolver._load_from_db("agent-1")


@pytest.mark.asyncio
async def test_model_kwargs_come_from_the_saved_model_selection() -> None:
    profile = await _load(_stored_agent(model_selection={"providerId": "openai", "modelKwargs": {"temperature": 0.2}}))

    assert profile is not None
    assert profile.model_kwargs == {"temperature": 0.2}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "model_selection",
    [None, {"providerId": "openai"}, {"modelKwargs": "not-a-dict"}],
    ids=["no-selection", "no-kwargs", "malformed-kwargs"],
)
async def test_model_kwargs_stay_unset_without_usable_saved_kwargs(model_selection: object) -> None:
    profile = await _load(_stored_agent(model_selection=model_selection))

    assert profile is not None
    assert profile.model_kwargs is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("tools", "sandbox_capable"),
    [(["external_cli", "web_search"], True), (["web_search"], False), ([], False)],
)
async def test_sandbox_capability_follows_the_agents_enabled_tools(tools: list[str], sandbox_capable: bool) -> None:
    with patch("app.config.external_cli_deploy.is_external_cli_deploy_supported", return_value=True):
        profile = await _load(_stored_agent(tools_allowed=tools))

    assert profile is not None
    assert profile.is_sandbox_capable is sandbox_capable


@pytest.mark.asyncio
async def test_unknown_builtin_tool_ids_reach_the_caller_instead_of_resolving_to_nothing() -> None:
    with pytest.raises(InvalidBuiltinToolIdsError, match="unknown IDs"):
        await _load(_stored_agent(tools_allowed=["no_such_tool"]))


@pytest.mark.asyncio
async def test_an_unknown_agent_resolves_to_no_profile_and_says_so(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING, logger="app.services.agent.profile.profile_resolver"):
        profile = await _load(None)

    assert profile is None
    assert "Agent 'agent-1' not found" in caplog.text


@pytest.mark.asyncio
async def test_any_other_load_failure_is_logged_and_resolves_to_no_profile(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.ERROR, logger="app.services.agent.profile.profile_resolver"):
        with patch(_GET_AGENT, new_callable=AsyncMock, side_effect=RuntimeError("database is locked")):
            profile = await AgentProfileResolver._load_from_db("agent-1")

    assert profile is None
    assert "Failed to resolve agent profile for 'agent-1'" in caplog.text
