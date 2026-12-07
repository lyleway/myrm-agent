"""A ``tool_start`` that follows the ``tasks_steps`` step of its call gives that record its arguments.

The streaming layer reports each tool invocation as a ``tasks_steps`` progress step first and sends the ``tool_start``
with the arguments after it. The step carries no arguments, so the record it opens takes them from the ``tool_start`` of
the same call instead of keeping an empty input for the whole invocation, and a step that already carries input keeps it.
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
async def test_tool_start_arguments_reach_the_record_the_step_created(tmp_path: Path) -> None:
    trace = await _trace_of(
        tmp_path,
        _event(1, "session_start"),
        _event(
            2,
            "tasks_steps",
            step_key="bash_code_execute_tool_tool",
            tool_call_id="call-3",
            tool_name="bash_code_execute_tool",
        ),
        _event(3, "tool_start", tool_name="bash_code_execute_tool", tool_call_id="call-3", args={"command": "pwd"}),
        _event(
            4,
            "tool_end",
            tool_name="bash_code_execute_tool",
            tool_call_id="call-3",
            duration_ms=25.0,
            output="ok\n",
        ),
        _event(5, "session_end"),
    )

    (call,) = trace.tool_calls
    assert call.input_data == {"args": {"command": "pwd"}}
    assert call.duration_ms == 25.0
    assert call.output_data == "ok\n"


@pytest.mark.asyncio
async def test_tool_start_does_not_replace_input_the_step_already_carries(tmp_path: Path) -> None:
    trace = await _trace_of(
        tmp_path,
        _event(1, "session_start"),
        _event(
            2,
            "tasks_steps",
            step_key="bash_code_execute_tool_tool",
            tool_call_id="call-4",
            tool_name="bash_code_execute_tool",
            command="ls",
        ),
        _event(3, "tool_start", tool_name="bash_code_execute_tool", tool_call_id="call-4", args={"command": "pwd"}),
        _event(4, "session_end"),
    )

    (call,) = trace.tool_calls
    assert call.input_data == {"command": "ls"}
