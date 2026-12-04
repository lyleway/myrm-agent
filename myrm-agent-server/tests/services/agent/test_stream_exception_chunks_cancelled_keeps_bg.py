"""A stream cut by ``asyncio.CancelledError`` marks the turn cancelled and leaves the background jobs of the chat running.

uvicorn worker timeouts and abrupt SSE disconnects raise ``asyncio.CancelledError`` *outside* the ``stream_loop`` body,
so the ``is_cancelled`` chunk-loop branch never runs. The turn ends there like a Stop does: the dev server or the build
the chat started beside it keeps going, and only deleting the chat ends it.
"""

from __future__ import annotations

import asyncio
from typing import cast
from unittest.mock import MagicMock

import pytest

from app.services.agent.params.workspace_resolve import chat_session_id
from app.services.agent.stream_session import stream_exception_chunks
from app.services.agent.stream_session.stream_session_types import AgentStreamSession
from tests.support.live_background_jobs import live_background_jobs


def _make_session(chat_id: str) -> tuple[AgentStreamSession, MagicMock]:
    session = MagicMock(spec=AgentStreamSession)
    session.request = MagicMock(chat_id=chat_id)
    session.params = MagicMock(message_id="msg-1")
    session.cancel_token = MagicMock()
    session.collector = MagicMock()
    return cast(AgentStreamSession, session), session.cancel_token.cancel


@pytest.mark.asyncio
async def test_cancelled_error_cancels_the_turn_and_leaves_the_background_jobs_running() -> None:
    chat_id = "chat-xyz"
    session, cancel = _make_session(chat_id)

    async with live_background_jobs() as jobs:
        job = await jobs.start(chat_session_id(chat_id))

        chunks = [
            chunk async for chunk in stream_exception_chunks.yield_stream_exception_chunks(session, asyncio.CancelledError())
        ]

        assert chunks == []
        cancel.assert_called_once()
        assert job.is_running
        assert job.status == "running"
