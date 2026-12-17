"""Drive ``iter_agent_stream_chunks`` over a scripted agent stream and read back the SSE events it emits.

The session is a plain in-memory stand-in with only the fields the loop reads; the collector is a mock so a test can
assert what the loop fed it. ``lane_votes`` fixes the lane heuristics, so a test chooses the lane instead of relying on
the heuristics.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Callable, Iterator, Sequence
from contextlib import contextmanager
from types import SimpleNamespace
from typing import cast
from unittest.mock import MagicMock, patch

from app.services.agent.stream_session import stream_loop
from app.services.agent.stream_session.stream_loop import (
    ApprovalTimeoutHolder,
    ClarificationTimeoutHolder,
    iter_agent_stream_chunks,
)
from app.services.agent.stream_session.stream_session_types import AgentStreamSession

CHAT_ID = "chat-stream-loop"
MESSAGE_ID = "msg-stream-loop"

Event = dict[str, object]
ScriptedStream = Callable[..., AsyncIterator[Event | str]]


def make_session(
    *,
    chat_id: str | None = CHAT_ID,
    locale: str = "en",
    goal_provider: object | None = None,
    resume_value: object | None = None,
    extra_context: dict[str, object] | None = None,
    pending_session_draft: object | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        request=SimpleNamespace(
            action_mode="agent",
            blueprint_id=None,
            mention_references=None,
            resume_value=resume_value,
            ephemeral_subagents=None,
            use_workflow=False,
            workflow_template_id=None,
            agent_config=None,
            chat_id=chat_id,
        ),
        routing_tier="complex",
        params=SimpleNamespace(message_id=MESSAGE_ID, locale=locale, enable_web_search=False),
        cancel_token=MagicMock(is_cancelled=False),
        steering_token=None,
        extra_context={} if extra_context is None else extra_context,
        stream_ttft_ms=None,
        stream_started_at_monotonic=0.0,
        collector=MagicMock(),
        goal_provider=goal_provider,
        pending_session_draft=pending_session_draft,
    )


@contextmanager
def lane_votes(*, escalate: bool = False, wiki: bool = False, suggest: bool = False) -> Iterator[None]:
    """Fix the three lane heuristics; by default all vote no, so the turn runs the scripted agent stream."""
    with (
        patch.object(stream_loop, "should_auto_escalate_workflow_for_session", return_value=escalate),
        patch.object(stream_loop, "should_use_wiki_knowledge_lane", return_value=wiki),
        patch.object(stream_loop, "should_suggest_workflow_for_session", return_value=suggest),
    ):
        yield


def scripted_stream(chunks: Sequence[Event | str], *, then_raise: BaseException | None = None) -> ScriptedStream:
    """An agent stream that replays ``chunks`` and then ends, or fails with ``then_raise``."""

    async def _stream(**_kwargs: object) -> AsyncIterator[Event | str]:
        for chunk in chunks:
            yield chunk
        if then_raise is not None:
            raise then_raise

    return _stream


async def drive_raw(session: SimpleNamespace, stream: ScriptedStream, *, received: list[str] | None = None) -> list[str]:
    """Run the loop over ``stream`` and return the SSE chunks exactly as it yields them.

    Pass ``received`` to see the chunks that arrived before the loop raised.
    """
    chunks = [] if received is None else received
    with patch.object(stream_loop, "ai_agent_service_stream", side_effect=stream):
        async for chunk in iter_agent_stream_chunks(
            cast(AgentStreamSession, session), ApprovalTimeoutHolder(), ClarificationTimeoutHolder()
        ):
            chunks.append(chunk)
    return chunks


async def drive(session: SimpleNamespace, stream: ScriptedStream) -> list[Event]:
    """Run the loop over ``stream`` and decode every SSE chunk it yields."""
    return [json.loads(chunk.removeprefix("data: ")) for chunk in await drive_raw(session, stream)]


def of_type(events: list[Event], kind: str) -> list[Event]:
    return [event for event in events if event["type"] == kind]


def as_dict(value: object) -> dict[str, object]:
    assert isinstance(value, dict)
    return value
