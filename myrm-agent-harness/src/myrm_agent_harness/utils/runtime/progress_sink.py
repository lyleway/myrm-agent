"""Tool-level progress sink — lets tools emit progress events directly to the Agent SSE stream.

Uses ContextVar so that any tool running inside BaseAgent.run() can push events
into the Agent's output_queue without explicit parameter passing.

[INPUT]
- core.events.types::AgentEventType (POS: SSE event type names)

[OUTPUT]
- ToolProgressSink: Protocol for emitting progress events
- get_tool_progress_sink() / set_tool_progress_sink(): ContextVar accessors
- create_queue_sink(): Factory to create a queue-backed sink
- announce_tool_result(): Pushes a tool's result into the stream as its ``tool_end`` and hands it back for the tool to return

[POS]
Progress event push mechanism. Tools implicitly obtain a sink via ContextVar to push intermediate progress events to the Agent SSE stream.
The stream carries a tool call's arguments as its Task Steps entry and never its result, so whatever a message shows from a result
(a card) is read from the ``tool_end`` the tool announces itself.

"""

from __future__ import annotations

import asyncio
import logging
from contextvars import ContextVar
from typing import Protocol

from myrm_agent_harness.core.events.types import AgentEventType

logger = logging.getLogger(__name__)

type _EventDict = dict[str, object]


class ToolProgressSink(Protocol):
    """Allows a tool to push intermediate events directly into the Agent SSE stream."""

    async def emit(self, event: _EventDict) -> None: ...


class _QueueSink:
    """Default sink implementation backed by an asyncio.Queue."""

    __slots__ = ("_message_id", "_queue")

    def __init__(self, queue: asyncio.Queue[_EventDict | object], message_id: str) -> None:
        self._queue = queue
        self._message_id = message_id

    async def emit(self, event: _EventDict) -> None:
        logger.info("ToolProgressSink emitting event: %s", event.get("type", "unknown"))
        event.setdefault("messageId", self._message_id)
        await self._queue.put(event)


_tool_progress_sink: ContextVar[ToolProgressSink | None] = ContextVar("_tool_progress_sink", default=None)


def get_tool_progress_sink() -> ToolProgressSink | None:
    """Retrieve the current progress sink (None when outside BaseAgent.run)."""
    return _tool_progress_sink.get()


def set_tool_progress_sink(sink: ToolProgressSink | None) -> None:
    """Set or clear the progress sink for the current async context."""
    _tool_progress_sink.set(sink)


def create_queue_sink(
    queue: asyncio.Queue[_EventDict | object],
    message_id: str,
) -> ToolProgressSink:
    """Create a ToolProgressSink backed by the given output queue."""
    return _QueueSink(queue, message_id)


async def announce_tool_result(tool_name: str, result: str) -> str:
    """Push ``result`` into the chat stream as the ``tool_end`` of ``tool_name`` and return it unchanged.

    The announcement comes last, after the work is done, and a call outside a chat stream has no channel and announces
    nothing.
    """
    sink = get_tool_progress_sink()
    if sink is not None:
        try:
            await sink.emit({"type": AgentEventType.TOOL_END.value, "tool_name": tool_name, "result": result})
        except Exception:
            # The work is done and paid for; failing the call here would make the model run it again.
            logger.warning("Failed to announce the result of %s to the stream.", tool_name, exc_info=True)
    return result
