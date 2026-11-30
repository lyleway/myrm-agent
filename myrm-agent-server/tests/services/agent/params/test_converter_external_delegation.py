"""The agent a turn is forced onto, and the user's agreement to share the chat with it, survive the conversion."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, patch

import pytest

from app.ai_agents.agents import GeneralAgentParams
from app.core.types.business import ModelConfig
from app.services.agent.params.converter import convert_to_general_agent_params
from app.services.agent.params.models import AgentRequest
from tests.api.agent.conftest import _build_mock_user_configs
from tests.api.agent.utils import get_model_selection


async def _convert(**overrides: Any) -> Any:
    request = AgentRequest(
        message_id="test-msg-external-delegation",
        chat_id="test-chat-external-delegation",
        query="Continue where we left off",
        model_selection=get_model_selection(),
        action_mode="agent",
        **overrides,
    )
    with patch("app.core.channel_bridge.config_loader.load_user_configs", AsyncMock(return_value=_build_mock_user_configs())):
        params, *_ = await convert_to_general_agent_params(request, [])
    return params


@pytest.mark.asyncio
async def test_the_forced_agent_and_the_agreement_to_share_the_chat_reach_the_agent_params() -> None:
    params = await _convert(force_external_agent="codex", external_history=True)

    assert (params.force_external_agent, params.external_history) == ("codex", True)


@pytest.mark.asyncio
async def test_a_turn_shares_the_chat_with_a_new_agent_only_when_it_says_so() -> None:
    params = await _convert(force_external_agent="codex")

    assert (params.force_external_agent, params.external_history) == ("codex", False)


def test_params_that_nobody_asked_to_share_the_chat_do_not_share_it() -> None:
    params = GeneralAgentParams(model_cfg=ModelConfig(model="gpt-4o", api_key="test-key"), query="hi")

    assert params.external_history is False
