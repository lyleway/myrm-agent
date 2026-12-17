"""A ``tool_failure`` of a call the streaming layer already reported as a ``tasks_steps`` step closes that same record.

The streaming layer reports each tool invocation as a ``tasks_steps`` progress step before the lifecycle events arrive.
The trace keeps one record per call: the failure closes the record the progress step opened instead of adding a second
one, so the call keeps the start time the progress step gave it.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from myrm_agent_harness.agent.event_log.backends.file_backend import FileEventLogBackend
from myrm_agent_harness.agent.event_log.trace_builder import build_trace
from myrm_agent_harness.agent.event_log.trace_types import ExecutionTrace
from myrm_agent_harness.agent.event_log.types import StructuredEvent

_SESSION = "sess-1"
_BASE_TS = 1_700_000_000.0


def _event(sequence: int, event_type: str, **data: object) -> StructuredEvent:
    return StructuredEvent(
        sequence=sequence,
        timestamp=_BASE_TS + sequence,
        event_type=event_type,
        session_id=_SESSION,
        data=dict(data),
    )


async def _trace_of(tmp_path: Path, *events: StructuredEvent) -> ExecutionTrace:
    backend = FileEventLogBackend(tmp_path, _SESSION)
    await backend.append(list(events))
    return await build_trace(backend, _SESSION)


@pytest.mark.asyncio
async def test_failure_closes_the_record_the_progress_step_opened(tmp_path: Path) -> None:
    trace = await _trace_of(
        tmp_path,
        _event(1, "session_start"),
        _event(2, "tasks_steps", step_key="bash_tool", tool_call_id="call-1", tool_name="bash"),
        _event(
            3,
            "tool_failure",
            tool_name="bash",
            tool_call_id="call-1",
            error="exit code 1",
            duration_ms=40.0,
            fault_side="owner",
        ),
        _event(4, "session_end"),
    )

    (call,) = trace.tool_calls
    assert call.tool_call_id == "call-1"
    assert call.start_time == _BASE_TS + 2
    assert call.end_time == _BASE_TS + 3
    assert call.success is False
    assert call.error == "exit code 1"
    assert call.duration_ms == 40.0
    assert call.fault_side == "owner"


@pytest.mark.asyncio
async def test_failure_without_a_fault_side_keeps_the_one_the_progress_step_named(tmp_path: Path) -> None:
    trace = await _trace_of(
        tmp_path,
        _event(1, "session_start"),
        _event(
            2,
            "tasks_steps",
            step_key="bash_tool_error",
            tool_call_id="call-2",
            tool_name="bash",
            status="error",
            error="exit code 1",
            fault_side="harness_tool",
        ),
        _event(3, "tool_failure", tool_name="bash", tool_call_id="call-2", error="exit code 1"),
        _event(4, "session_end"),
    )

    (call,) = trace.tool_calls
    assert call.success is False
    assert call.fault_side == "harness_tool"
