"""A tool tells the chat stream what it answered through ``announce_tool_result``, and a stream that cannot be told never fails the call.

[INPUT]
- myrm_agent_harness.utils.runtime.progress_sink::announce_tool_result, create_queue_sink, set_tool_progress_sink (POS: the channel through which a running tool reaches the stream)

[OUTPUT]
Fails when an announcement is not the ``tool_end`` of the tool carrying the answer unchanged, when a call outside a chat
stream announces something or changes its answer, or when a stream that cannot be told fails the call.

[POS]
tests/utils/runtime/test_progress_sink.py; the queue sink of a chat stream is real, the closed stream is the one double.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator

import pytest

from myrm_agent_harness.utils.runtime.progress_sink import (
    announce_tool_result,
    create_queue_sink,
    set_tool_progress_sink,
)

_LOGGER = "myrm_agent_harness.utils.runtime.progress_sink"


class _ClosedStream:
    async def emit(self, event: dict[str, object]) -> None:
        raise RuntimeError("the stream is closed")


@pytest.fixture(autouse=True)
async def _no_stream_left_behind() -> AsyncIterator[None]:
    yield
    set_tool_progress_sink(None)


async def test_the_answer_goes_into_the_stream_as_the_tool_end_of_the_tool() -> None:
    queue: asyncio.Queue[dict[str, object] | object] = asyncio.Queue()
    set_tool_progress_sink(create_queue_sink(queue, "message-1"))

    assert await announce_tool_result("kanban_add_task", '{"status": "added"}') == '{"status": "added"}'

    assert queue.get_nowait() == {
        "type": "tool_end",
        "tool_name": "kanban_add_task",
        "result": '{"status": "added"}',
        "messageId": "message-1",
    }
    assert queue.empty()


async def test_a_call_outside_a_chat_stream_announces_nothing_and_returns_the_answer() -> None:
    set_tool_progress_sink(None)

    assert await announce_tool_result("cron_manage_tool", "answer") == "answer"


async def test_a_stream_that_cannot_be_told_never_fails_the_call(caplog: pytest.LogCaptureFixture) -> None:
    set_tool_progress_sink(_ClosedStream())

    with caplog.at_level(logging.WARNING, logger=_LOGGER):
        assert await announce_tool_result("video_tool", "answer") == "answer"

    assert [record.name for record in caplog.records] == [_LOGGER]
    assert "video_tool" in caplog.records[0].getMessage()
