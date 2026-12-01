"""The warnings of a turn's @ references reach the client as codes with their numbers, ahead of the turn's own chunks.

[INPUT]
- app.services.agent.stream_session.stream_chunks::generate_cancellable_stream (POS: SSE chunk generator under test)
- app.services.agent.params.reference_warnings::ContextReferenceWarning (POS: the warning each event carries)

[OUTPUT]
- Pins the `context_reference_warning` event shape: `data` holds `code` and `params` and no sentence, one event per
  warning in the order the pipeline produced them, before the first chunk of the turn

[POS]
The client words each code in the user's language, so the stream must carry the code and the numbers and nothing the
client would have to parse or display as it is.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import cast
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import Request
from myrm_agent_harness.agent.streaming.stream_buffer import GlobalStreamRegistry
from myrm_agent_harness.utils.runtime.cancellation import CancellationToken

from app.ai_agents.agents import GeneralAgentParams
from app.core.types import ModelConfig
from app.services.agent.params.models import AgentRequest
from app.services.agent.params.reference_warnings import ContextReferenceWarning
from app.services.agent.stream_session import stream_chunks
from app.services.agent.stream_session.stream_session_types import AgentStreamSession
from app.services.agent.streaming_support.stream_collector import StreamContentCollector


def _session(warnings: list[ContextReferenceWarning]) -> AgentStreamSession:
    return AgentStreamSession(
        request=AgentRequest(message_id="msg-warn", chat_id="chat-warn", query="hello"),
        http_request=cast(Request, None),
        params=GeneralAgentParams(
            message_id="msg-warn",
            chat_id="chat-warn",
            query="hello",
            model_cfg=ModelConfig(model="claude-3-7-sonnet", api_key="sk-test"),
        ),
        cancel_token=CancellationToken(request_id="msg-warn"),
        steering_token=None,
        routing_tier=None,
        archive_restore_results=[],
        registry=cast(GlobalStreamRegistry, None),
        collector=StreamContentCollector(chat_id="chat-warn"),
        goal_provider=None,
        extra_context={},
        context_warnings=warnings,
    )


async def _chunks(session: AgentStreamSession) -> list[str]:
    async def turn_chunks(*_args: object, **_kwargs: object) -> AsyncIterator[str]:
        yield "turn-chunk"

    with (
        patch("app.core.channel_bridge.config_loader.load_user_configs", new_callable=AsyncMock, return_value=None),
        patch(
            "app.services.agent.stream_session.migration_readiness_preflight.resolve_and_build_migration_readiness_gap_sse_event",
            new_callable=AsyncMock,
            return_value=(None, None),
        ),
        patch.object(stream_chunks, "iter_agent_stream_chunks", turn_chunks),
        patch.object(stream_chunks, "finalize_agent_stream_session", AsyncMock()),
    ):
        return [chunk async for chunk in stream_chunks.generate_cancellable_stream(session)]


@pytest.mark.asyncio
async def test_each_warning_is_one_event_with_its_code_and_numbers_before_the_turn_chunks() -> None:
    warnings = [
        ContextReferenceWarning("reference_limit", {"limit": 10, "total": 12, "skipped": 2}),
        ContextReferenceWarning("workspace_unavailable"),
    ]

    chunks = await _chunks(_session(warnings))

    assert chunks[-1] == "turn-chunk"
    events = [json.loads(chunk.removeprefix("data: ")) for chunk in chunks[:-1]]
    assert events == [
        {
            "type": "context_reference_warning",
            "messageId": "msg-warn",
            "data": {"code": "reference_limit", "params": {"limit": 10, "total": 12, "skipped": 2}},
        },
        {
            "type": "context_reference_warning",
            "messageId": "msg-warn",
            "data": {"code": "workspace_unavailable", "params": {}},
        },
    ]


@pytest.mark.asyncio
async def test_a_turn_without_warnings_streams_no_warning_event() -> None:
    chunks = await _chunks(_session([]))

    assert chunks == ["turn-chunk"]
