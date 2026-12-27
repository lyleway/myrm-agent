"""The iteration-limit event reports the rounds a run used against its budget, not graph steps or a fault side."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from langgraph.errors import GraphRecursionError

from myrm_agent_harness.agent.streaming.recovery.stream_recovery_turn_end import StreamTurnEndRecoveryMixin


class _Recovery(StreamTurnEndRecoveryMixin):
    def __init__(self, ctx: SimpleNamespace, compactor: SimpleNamespace) -> None:
        self._ctx = ctx
        self._compactor = compactor


def _tool_round(call_id: str) -> list[AIMessage | ToolMessage]:
    return [
        AIMessage(content="", tool_calls=[{"name": "search", "args": {}, "id": call_id}]),
        ToolMessage(content="result", tool_call_id=call_id),
    ]


async def _limit_event(input_messages: list[BaseMessage], messages: list[BaseMessage]) -> dict[str, object]:
    compactor = SimpleNamespace(put=AsyncMock())
    ctx = SimpleNamespace(
        run_config={"recursion_limit": 240},
        round_budget=60,
        stats=SimpleNamespace(node_execution_count=233),
        message_id="msg-1",
    )
    with patch.object(StreamTurnEndRecoveryMixin, "_grace_call_summary", AsyncMock()):
        handled = await _Recovery(ctx, compactor)._handle_iteration_limit(
            GraphRecursionError("limit"), messages, len(input_messages)
        )
    assert handled is True
    event: dict[str, object] = compactor.put.await_args.args[0]
    return event


@pytest.mark.asyncio
async def test_limit_event_counts_tool_rounds_against_the_budget() -> None:
    input_messages: list[BaseMessage] = [HumanMessage(content="question")]
    messages: list[BaseMessage] = [
        *input_messages,
        *_tool_round("call-1"),
        *_tool_round("call-2"),
        AIMessage(content="partial answer without tool calls"),
    ]

    event = await _limit_event(input_messages, messages)

    assert event == {
        "type": "iteration_limit_reached",
        "data": {"rounds_used": 2, "round_budget": 60},
        "messageId": "msg-1",
    }


@pytest.mark.asyncio
async def test_rounds_in_the_input_history_are_not_charged_to_this_attempt() -> None:
    input_messages: list[BaseMessage] = [
        HumanMessage(content="earlier question"),
        *_tool_round("old-1"),
        AIMessage(content="earlier answer"),
        HumanMessage(content="new question"),
    ]
    messages: list[BaseMessage] = [*input_messages, *_tool_round("call-1")]

    event = await _limit_event(input_messages, messages)

    assert event["data"] == {"rounds_used": 1, "round_budget": 60}
