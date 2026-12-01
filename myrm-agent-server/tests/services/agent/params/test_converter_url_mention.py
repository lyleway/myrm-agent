"""One web-fetch decision serves both the bind of web_fetch_tool and the @url fragment of the same turn.

[INPUT]
- app.services.agent.params.converter::convert_to_general_agent_params (POS: request conversion under test)
- app.services.agent.params.models::AgentRequest, MentionReferenceRequest (POS: request DTO and its references)

[OUTPUT]
- Pins that an agent holding the net_fetch capability (or declaring none) is pointed at web_fetch_tool, and that one
  whose capabilities omit it has the tool unbound and is told the page was not read

[POS]
The converter derives ``enable_web_fetch`` once and hands it to the enrichment stage and to the agent params, so the
message never sends the model to a tool the agent does not have.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from app.ai_agents.agents import GeneralAgentParams
from app.services.agent.params import converter
from app.services.agent.params.models import AgentRequest, MentionReferenceRequest
from tests.api.agent.conftest import _build_mock_user_configs
from tests.api.agent.utils import get_model_selection

_URL = "https://example.com/a"


async def _convert(security: dict[str, object] | None) -> GeneralAgentParams:
    request = AgentRequest(
        message_id="test-msg-url-mention",
        chat_id="test-chat-url-mention",
        query="Summarize this page",
        model_selection=get_model_selection(),
        action_mode="agent",
        mention_references=[MentionReferenceRequest(type="url", url=_URL, label=f"@url:{_URL}")],
    )
    apply_agent_profile = converter.apply_agent_profile

    async def with_security(*args: object, **kwargs: object) -> object:
        profile = await apply_agent_profile(*args, **kwargs)
        profile.agent_security_raw = security
        return profile

    with (
        patch("app.core.channel_bridge.config_loader.load_user_configs", AsyncMock(return_value=_build_mock_user_configs())),
        patch.object(converter, "apply_agent_profile", with_security),
    ):
        params, *_ = await converter.convert_to_general_agent_params(request, [])
    return params


@pytest.mark.parametrize("security", [None, {"capabilities": []}, {"capabilities": ["net_fetch", "file_read"]}])
async def test_an_agent_that_can_fetch_is_pointed_at_the_tool(security: dict[str, object] | None) -> None:
    params = await _convert(security)

    assert params.enable_web_fetch is True
    assert isinstance(params.query, str)
    assert _URL in params.query
    assert "Read it with web_fetch_tool" in params.query


async def test_an_agent_without_the_capability_has_no_tool_and_is_told_the_page_was_not_read() -> None:
    params = await _convert({"capabilities": ["file_read"]})

    assert params.enable_web_fetch is False
    assert isinstance(params.query, str)
    assert f"{_URL} was not read" in params.query
    assert "Read it with web_fetch_tool" not in params.query
