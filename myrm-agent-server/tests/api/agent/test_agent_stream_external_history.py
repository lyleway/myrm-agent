"""API contract: the stream request carries the user's agreement to hand the chat to a directly chosen external agent.

The agreement is the only thing that lets an agent the chat never talked to receive the chat's earlier messages, so the
whole hop from the request body to the agent's turn has to keep it exactly as the user gave it.
"""

from __future__ import annotations

import uuid
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from tests.api.agent.test_agent_stream_retry_contract_e2e import _SKIP_PREWARM, _collect_agent_stream_events
from tests.api.agent.utils import get_lite_model_selection


@pytest.mark.integration
@pytest.mark.asyncio
@pytest.mark.parametrize("shared", [True, False])
async def test_agent_stream_hands_the_agreement_to_the_turn_as_given(app, *, shared: bool) -> None:
    """A request that says the user agreed reaches the turn as agreed; one that says nothing reaches it as not agreed."""

    async def _mock_process_stream(*_args: object, **_kwargs: object):
        yield {"type": "message", "data": "ok"}

    mock_agent = MagicMock()
    mock_agent.process_stream = MagicMock(side_effect=_mock_process_stream)
    mock_agent.release_pooled_session = AsyncMock()
    mock_agent.agent = None

    payload: dict[str, object] = {
        "message_id": f"msg-external-history-{uuid.uuid4().hex[:8]}",
        "query": "Carry on from here.",
        "chat_id": f"chat-external-history-{uuid.uuid4().hex[:8]}",
        "model_selection": get_lite_model_selection(),
        "action_mode": "agent",
        "timezone": "UTC",
        "enable_memory": False,
        "force_external_agent": "codex",
    }
    if shared:
        payload["external_history"] = True

    mock_coordinator = MagicMock()
    mock_coordinator.join_for_turn = AsyncMock(return_value=_SKIP_PREWARM)

    with (
        patch("app.services.agent.streaming.AgentFactory.create_general_agent", return_value=mock_agent),
        patch("app.services.agent.streaming.convert_chat_history", new=AsyncMock(return_value=[])),
        patch(
            "app.services.chat.conversation_recall_index_service.ConversationRecallIndexService.append_message",
            new=AsyncMock(),
        ),
        patch(
            "app.services.agent.execution_cache.prewarm.coordinator.get_turn_prewarm_coordinator",
            return_value=mock_coordinator,
        ),
    ):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
            events = await _collect_agent_stream_events(client, payload)

    assert any(event.get("type") == "message" for event in events), events
    kwargs = mock_agent.process_stream.call_args.kwargs
    assert (kwargs["force_external_agent"], kwargs["external_history"]) == ("codex", shared)
