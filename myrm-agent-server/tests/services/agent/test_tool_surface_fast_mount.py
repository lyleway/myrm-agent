"""A fast turn is a one-shot answer run: it mounts no built-in tool toggle, whatever the saved profile lists.

The only built-in capability on that surface is the read-only file access over spill files and uploads that the
surface itself grants. It caps its own rounds and drops the round cap and engine parameters a saved profile carries.
An agent turn keeps the budget its own profile carries.
"""

from __future__ import annotations

import pytest
from myrm_agent_harness.agent.meta_tools.mount_policy import FileAccessMode
from myrm_agent_harness.toolkits.web_search import SearchServiceConfig

from app.services.agent.builtin_agent_specs import _BUILTIN_AGENTS
from app.services.agent.params.conversion import ConfigSources, ProfileContext, resolve_tool_surface
from app.services.agent.params.models import AgentRequest


def _sources_with_search() -> ConfigSources:
    """Sources whose search service is already resolved, so surface resolution reloads no configuration."""
    return ConfigSources(
        search_cfg=SearchServiceConfig(search_service="tavily", api_key="test-key"),
        search_is_user_configured=True,
        embedding_cfg=None,
        mcp_configs=None,
    )


def _fast_request(**extra: object) -> AgentRequest:
    return AgentRequest.model_validate(
        {"message_id": "m-1", "chat_id": "c-1", "query": "Latest Python release?", "action_mode": "fast", **extra}
    )


@pytest.mark.asyncio
async def test_a_fast_turn_mounts_no_builtin_toggle_even_when_the_profile_lists_them() -> None:
    profile = ProfileContext(enabled_builtin_tools=["web_search", "code_execute", "browser", "cron"])

    surface = await resolve_tool_surface(_fast_request(), profile, _sources_with_search())

    flags = surface.tool_flags
    assert surface.is_fast
    assert flags["enable_shell_tools"] is False
    assert flags["enable_browser"] is False
    assert flags["enable_cron_eager"] is False
    assert flags["file_access_mode"] == FileAccessMode.SPILL_AND_UPLOADS


# The budget a saved profile can carry: a preset row of an earlier release, or a user's agent that sets its own cap.
_PROFILE_ROUND_CAP = 30
_PROFILE_ENGINE_PARAMS: dict[str, object] = {"max_tool_calls": 8}
# The round cap a fast turn sets for itself, below the product default so the loop guards nudge at rounds 42 and 54.
_FAST_ROUND_CAP = 60


@pytest.mark.asyncio
async def test_a_fast_turn_caps_its_rounds_and_drops_the_engine_parameters_a_profile_carries() -> None:
    profile = ProfileContext(
        enabled_builtin_tools=[], agent_max_iterations=_PROFILE_ROUND_CAP, engine_params=dict(_PROFILE_ENGINE_PARAMS)
    )

    await resolve_tool_surface(_fast_request(), profile, _sources_with_search())

    assert (profile.agent_max_iterations, profile.engine_params) == (_FAST_ROUND_CAP, None)


@pytest.mark.asyncio
async def test_an_agent_turn_keeps_the_budget_its_own_profile_carries() -> None:
    profile = ProfileContext(
        enabled_builtin_tools=["web_search"],
        agent_max_iterations=_PROFILE_ROUND_CAP,
        engine_params=dict(_PROFILE_ENGINE_PARAMS),
    )
    request = AgentRequest.model_validate(
        {"message_id": "m-1", "chat_id": "c-1", "query": "Latest Python release?", "action_mode": "agent"}
    )

    surface = await resolve_tool_surface(request, profile, _sources_with_search())

    assert not surface.is_fast
    assert (profile.agent_max_iterations, profile.engine_params) == (_PROFILE_ROUND_CAP, _PROFILE_ENGINE_PARAMS)


def test_the_quick_search_preset_row_carries_no_budget() -> None:
    preset = next(spec for spec in _BUILTIN_AGENTS if spec.id == "builtin-fast-search")

    assert (preset.max_iterations, preset.engine_params) == (None, None)


@pytest.mark.asyncio
@pytest.mark.parametrize("field", ["search_depth", "searchDepth"])
@pytest.mark.parametrize("old_client_depth", ["deep", "normal", "anything"])
async def test_a_request_from_an_older_client_that_still_names_a_search_depth_runs_with_the_fast_round_cap(
    field: str, old_client_depth: str
) -> None:
    profile = ProfileContext(
        enabled_builtin_tools=[], agent_max_iterations=_PROFILE_ROUND_CAP, engine_params=dict(_PROFILE_ENGINE_PARAMS)
    )

    surface = await resolve_tool_surface(_fast_request(**{field: old_client_depth}), profile, _sources_with_search())

    assert surface.is_fast
    assert (profile.agent_max_iterations, profile.engine_params) == (_FAST_ROUND_CAP, None)
