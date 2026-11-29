"""A resume runs as the agent the first turn of the chat stored, read from the real chat row."""

from __future__ import annotations

from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.agent.params import AgentRequest
from app.services.agent.stream_session.chat_history_bootstrap import persist_user_message
from app.services.agent.stream_session.resume_agent_bind import bind_resumed_agent


async def _chat_started_as(agent_id: str | None) -> str:
    """Commit the chat row the way the first turn of a stream does and return the chat id."""
    chat_id = f"resume-{uuid4().hex[:8]}"
    first = AgentRequest(message_id=f"msg-{uuid4().hex[:8]}", chat_id=chat_id, agent_id=agent_id, query="hello")

    persisted = await persist_user_message(first, text_content="hello")

    assert persisted is not None and persisted.pending_draft is not None
    await persisted.pending_draft.commit_if_pending()
    return chat_id


def _resume(chat_id: str, agent_id: str | None) -> AgentRequest:
    return AgentRequest(
        message_id=f"msg-{uuid4().hex[:8]}", chat_id=chat_id, agent_id=agent_id, resume_value={"decision": "approve"}
    )


@pytest.mark.asyncio
async def test_a_resume_runs_as_the_agent_the_first_turn_stored(db_session: AsyncSession) -> None:
    chat_id = await _chat_started_as("agent-7")
    named_by_the_page = _resume(chat_id, "builtin-general")
    naming_nothing = _resume(chat_id, None)

    await bind_resumed_agent(named_by_the_page)
    await bind_resumed_agent(naming_nothing)

    assert named_by_the_page.agent_id == "agent-7"
    assert naming_nothing.agent_id == "agent-7"


@pytest.mark.asyncio
async def test_a_chat_that_started_without_an_agent_keeps_what_the_resume_names(db_session: AsyncSession) -> None:
    chat_id = await _chat_started_as(None)
    named = _resume(chat_id, "builtin-general")
    unnamed = _resume(chat_id, None)

    await bind_resumed_agent(named)
    await bind_resumed_agent(unnamed)

    assert named.agent_id == "builtin-general"
    assert unnamed.agent_id is None


@pytest.mark.asyncio
async def test_a_resume_of_a_chat_nobody_stored_keeps_what_it_names(db_session: AsyncSession) -> None:
    request = _resume(f"never-stored-{uuid4().hex[:8]}", "builtin-general")

    await bind_resumed_agent(request)

    assert request.agent_id == "builtin-general"
