"""Shared helpers for the ACP callback handler tests: the handler a test drives and the events it queues."""

from __future__ import annotations

from myrm_agent_harness.toolkits.acp.runtime.acp.callback import AcpCallbackHandler
from myrm_agent_harness.toolkits.acp.types import (
    RuntimeConfig,
    RuntimeEvent,
)
from tests.toolkits.acp.host_paths import absolute

_WORKSPACE = absolute("tmp", "ws")


def _handler() -> AcpCallbackHandler:
    handler = AcpCallbackHandler(RuntimeConfig(backend_type="acp", command="dummy"), agent="mock", workspace=_WORKSPACE)
    handler.begin_turn(None, "s1")
    return handler


def _queued(handler: AcpCallbackHandler) -> list[RuntimeEvent]:
    events: list[RuntimeEvent] = []
    while not handler.event_queue.empty():
        queued = handler.event_queue.get_nowait()
        assert queued is not None
        events.append(queued)
    return events
