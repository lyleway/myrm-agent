"""A turn forced onto one external agent hands it the chat's earlier messages as a provider, never as text in the prompt."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from langchain_core.messages import AIMessage, HumanMessage
from myrm_agent_harness.api.delegation import BriefTurn

from app.ai_agents.general_agent.stream_pipeline import execute_stream_pipeline
from tests.support.forced_delegate_agent import forced_delegate_agent, saved_security

_LINEAGE = "app.services.external_agents.delegation.relay.chat_lineage_holds_session"


@pytest.fixture(autouse=True)
def _saved_policy_allows_the_agent():
    with saved_security({"permissions": {"invoke_external_agent": "allow"}}):
        yield


async def _run(chat_id: str | None, history: list[object] | None, *, external_history: bool = False) -> list[object]:
    agent = forced_delegate_agent(backends=["echo-cli"])
    agent._runtime_pool_scope_id = chat_id
    # Without the user's agreement the turn does not mention it at all, so its default is what is under test.
    agreement = {"external_history": True} if external_history else {}
    _ = [
        event
        async for event in execute_stream_pipeline(
            agent, "next question", history, chat_id=chat_id, force_external_agent="echo-cli", **agreement
        )
    ]
    return agent.histories


async def test_the_earlier_messages_reach_the_delegate_as_a_provider_that_reads_them_when_asked() -> None:
    (provider,) = await _run("chat-1", [HumanMessage("what is 2+2?"), AIMessage("4")])

    assert callable(provider)
    with patch(_LINEAGE, new=AsyncMock(return_value=True)) as holds:
        turns = await provider()
    assert turns == [BriefTurn("user", "what is 2+2?"), BriefTurn("assistant", "4")]
    holds.assert_awaited_once_with("chat-1", "echo-cli")


async def test_the_provider_gives_nothing_to_an_agent_the_chat_never_talked_to() -> None:
    (provider,) = await _run("chat-1", [HumanMessage("what is 2+2?"), AIMessage("4")])

    assert callable(provider)
    with patch(_LINEAGE, new=AsyncMock(return_value=False)):
        assert await provider() == []


async def test_the_users_agreement_reaches_the_provider_and_hands_a_new_agent_the_messages() -> None:
    (provider,) = await _run("chat-1", [HumanMessage("what is 2+2?"), AIMessage("4")], external_history=True)

    assert callable(provider)
    with patch(_LINEAGE, new=AsyncMock(return_value=False)) as holds:
        turns = await provider()
    assert turns == [BriefTurn("user", "what is 2+2?"), BriefTurn("assistant", "4")]
    holds.assert_not_awaited()


@pytest.mark.parametrize("history", [None, []], ids=["none", "empty"])
async def test_a_chat_with_no_earlier_messages_hands_the_delegate_no_provider(history: list[object] | None) -> None:
    assert await _run("chat-1", history) == [None]


async def test_a_turn_without_a_chat_hands_the_delegate_no_provider() -> None:
    assert await _run(None, [HumanMessage("hello")]) == [None]
