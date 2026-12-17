"""The passage a user quoted survives the conversion of the request into the params the agent is built from.

The passages are the ones of shared/config/agent_request_quote.json, which the route test
(tests/api/agents/general_agent/test_quote_request_contract.py) and the web client hold to as well.
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from app.ai_agents.agents import GeneralAgentParams
from app.services.agent.params.converter import convert_to_general_agent_params
from app.services.agent.params.models import AgentRequest
from tests.api.agent.conftest import _build_mock_user_configs
from tests.api.agent.utils import get_model_selection

_PASSAGES: list[str] = json.loads(
    (Path(__file__).resolve().parents[5] / "shared" / "config" / "agent_request_quote.json").read_text(encoding="utf-8")
)["passages"]


async def _convert(quote: str | None) -> GeneralAgentParams:
    request = AgentRequest(
        message_id="test-msg-quote",
        chat_id="test-chat-quote",
        query="What does this mean?",
        model_selection=get_model_selection(),
        action_mode="agent",
        quote=quote,
    )
    with patch("app.core.channel_bridge.config_loader.load_user_configs", AsyncMock(return_value=_build_mock_user_configs())):
        params, *_ = await convert_to_general_agent_params(request, [])
    return params


@pytest.mark.asyncio
@pytest.mark.parametrize("passage", _PASSAGES, ids=range(len(_PASSAGES)))
async def test_the_quoted_passage_reaches_the_agent_params_unchanged(passage: str) -> None:
    assert (await _convert(passage)).quote == passage


@pytest.mark.asyncio
async def test_a_message_without_a_quote_has_none_in_its_params() -> None:
    assert (await _convert(None)).quote is None
