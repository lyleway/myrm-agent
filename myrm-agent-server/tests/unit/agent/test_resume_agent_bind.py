"""A resumed turn runs as the agent the chat row stores, whatever the client names."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.services.agent.params import AgentRequest
from app.services.agent.stream_session.resume_agent_bind import bind_resumed_agent

GET_CHAT = "app.services.chat.chat_service.ChatService.get_chat_metadata"

# What a page sends to answer a parked run: the answers to the approval cards, or the answer to the plan card.
ANSWERS: dict[str, dict[str, object]] = {
    "approval": {"decisions": [{"type": "approve"}]},
    "plan approved": {"action": "confirm"},
    "plan edited": {"action": "edit", "edited_todos": [{"id": "p1", "content": "Alpha", "status": "pending"}]},
    "plan skipped": {"action": "skip"},
}


def _request(
    *, agent_id: str | None = None, chat_id: str | None = "chat-1", resume: bool = True, answer: dict[str, object] | None = None
) -> AgentRequest:
    return AgentRequest(
        message_id="msg-1",
        chat_id=chat_id,
        agent_id=agent_id,
        resume_value=(answer or ANSWERS["approval"]) if resume else None,
    )


def _chat(agent_id: str | None) -> MagicMock:
    return MagicMock(id="chat-1", agent_id=agent_id)


@pytest.mark.asyncio
@pytest.mark.parametrize("answer", ANSWERS.values(), ids=ANSWERS.keys())
async def test_a_resume_that_names_no_agent_runs_as_the_agent_of_the_chat(answer: dict[str, object]) -> None:
    """Whatever card the page answers: the approval cards and the plan card resume through the same request."""
    request = _request(answer=answer)

    with patch(GET_CHAT, AsyncMock(return_value=_chat("agent-7"))):
        await bind_resumed_agent(request)

    assert request.agent_id == "agent-7"


@pytest.mark.asyncio
async def test_the_agent_of_the_chat_wins_over_the_one_the_client_names() -> None:
    """A page that has not re-bound its agent after a reload names the general agent for a chat of another one."""
    request = _request(agent_id="builtin-general")

    with patch(GET_CHAT, AsyncMock(return_value=_chat("agent-7"))):
        await bind_resumed_agent(request)

    assert request.agent_id == "agent-7"


@pytest.mark.asyncio
@pytest.mark.parametrize("stored", [None, "", "default"], ids=["no agent", "empty", "default"])
async def test_a_chat_that_stores_no_agent_keeps_what_the_request_names(stored: str | None) -> None:
    named = _request(agent_id="agent-9")
    unnamed = _request()

    with patch(GET_CHAT, AsyncMock(return_value=_chat(stored))):
        await bind_resumed_agent(named)
        await bind_resumed_agent(unnamed)

    assert named.agent_id == "agent-9"
    assert unnamed.agent_id is None


@pytest.mark.asyncio
async def test_a_chat_without_a_row_keeps_what_the_request_names() -> None:
    request = _request(agent_id="agent-9")

    with patch(GET_CHAT, AsyncMock(return_value=None)):
        await bind_resumed_agent(request)

    assert request.agent_id == "agent-9"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "request_",
    [_request(resume=False), _request(chat_id=None)],
    ids=["a new turn", "no chat"],
)
async def test_only_a_resume_of_a_chat_reads_the_chat(request_: AgentRequest) -> None:
    lookup = AsyncMock(return_value=_chat("agent-7"))

    with patch(GET_CHAT, lookup):
        await bind_resumed_agent(request_)

    lookup.assert_not_awaited()
    assert request_.agent_id is None


@pytest.mark.asyncio
async def test_a_failed_lookup_is_not_swallowed() -> None:
    """Running the resumed turn as another agent would put its writes in another agent's wiki, so the resume fails instead."""
    request = _request(agent_id="builtin-general")

    with patch(GET_CHAT, AsyncMock(side_effect=RuntimeError("database is locked"))):
        with pytest.raises(RuntimeError, match="database is locked"):
            await bind_resumed_agent(request)

    assert request.agent_id == "builtin-general"
