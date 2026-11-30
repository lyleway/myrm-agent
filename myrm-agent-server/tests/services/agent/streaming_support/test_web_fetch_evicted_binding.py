"""The stored copy of a long page read is filed on the web_fetch step of its own call, in the saved message.

The event under test is the one the web_fetch tool really emits (its own emitter, the shared evicted-ref
payload builder); the collector is the one that builds the saved message from the stream.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from myrm_agent_harness.agent.context_management.infra.evicted import (
    build_delivery_footer,
    emit_evicted_ref,
    persist_evicted_content,
)
from myrm_agent_harness.core.context_vars import current_tool_call_id_var
from myrm_agent_harness.toolkits.web_fetch.processing import spill as spill_mod
from myrm_agent_harness.toolkits.web_fetch.processing.spill import (
    emit_web_fetch_evicted_ref,
    set_evicted_content_callbacks,
)

from app.services.agent.streaming_support.evicted_output import BASH_EXECUTE_TOOL
from app.services.agent.streaming_support.stream_collector import StreamContentCollector

_WEB_FETCH_TOOL = "web_fetch_tool"
_STORED_COPY = "web_fetch_abcd1234.md"


@pytest.fixture(autouse=True)
def _real_evicted_wiring() -> Iterator[None]:
    """Wire the tool's emitter the way the agent runtime does at session start."""
    previous = spill_mod._evicted_callbacks_var.get()
    set_evicted_content_callbacks(
        persist_fn=persist_evicted_content,
        build_footer_fn=build_delivery_footer,
        emit_ref_fn=emit_evicted_ref,
    )
    yield
    spill_mod._evicted_callbacks_var.set(previous)


@pytest.fixture
def stream_events(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, object]]:
    """The events the run's stream carries for what the tool emits (the dispatcher wraps the payload as ``data``)."""
    events: list[dict[str, object]] = []

    async def _carry(event_type: str, payload: dict[str, object]) -> None:
        events.append({"type": event_type, "data": payload})

    monkeypatch.setattr("myrm_agent_harness.utils.event_utils.dispatch_custom_event", _carry)
    return events


def _web_fetch_step(call_id: str) -> dict[str, object]:
    return {
        "type": "tasks_steps",
        "step_key": "web_fetch_tool_tool",
        "tool_name": _WEB_FETCH_TOOL,
        "tool_call_id": call_id,
        "status": "running",
        "data": [{"url": f"https://example.com/{call_id}"}],
    }


def _saved_steps(collector: StreamContentCollector) -> list[dict[str, object]]:
    collector.feed_event({"type": "message_end"})
    extra = collector.extra_data
    assert extra is not None
    steps = extra["progressSteps"]
    assert isinstance(steps, list)
    return steps


async def test_a_long_page_of_the_second_call_is_filed_on_that_calls_step_and_no_other(
    stream_events: list[dict[str, object]],
) -> None:
    collector = StreamContentCollector()
    collector.feed_event(_web_fetch_step("call-1"))
    collector.feed_event(_web_fetch_step("call-2"))

    token = current_tool_call_id_var.set("call-2")
    try:
        await emit_web_fetch_evicted_ref(_STORED_COPY, stored_chars=90_000, total_lines=1_200)
    finally:
        current_tool_call_id_var.reset(token)
    for event in stream_events:
        collector.feed_event(event)

    first, second = _saved_steps(collector)
    assert second["tool_call_id"] == "call-2"
    assert second["evicted_file_ref"] == _STORED_COPY
    assert second["evicted_stored_chars"] == 90_000
    assert second["evicted_total_lines"] == 1_200
    assert "stdout" not in second  # a page is no terminal output: the saved message shows the saved-copy card
    assert "evicted_file_ref" not in first


async def test_the_saved_message_gains_no_step_of_another_tool_for_the_stored_copy(
    stream_events: list[dict[str, object]],
) -> None:
    collector = StreamContentCollector()
    collector.feed_event(_web_fetch_step("call-1"))

    token = current_tool_call_id_var.set("call-1")
    try:
        await emit_web_fetch_evicted_ref(_STORED_COPY, stored_chars=90_000, total_lines=1_200)
    finally:
        current_tool_call_id_var.reset(token)
    for event in stream_events:
        collector.feed_event(event)

    steps = _saved_steps(collector)
    assert [step["tool_name"] for step in steps] == [_WEB_FETCH_TOOL]
    assert BASH_EXECUTE_TOOL not in {step["tool_name"] for step in steps}


async def test_without_a_call_id_the_stored_copy_is_still_filed_on_the_web_fetch_step(
    stream_events: list[dict[str, object]],
) -> None:
    collector = StreamContentCollector()
    collector.feed_event(_web_fetch_step("call-1"))

    await emit_web_fetch_evicted_ref(_STORED_COPY, stored_chars=90_000, total_lines=1_200)
    for event in stream_events:
        collector.feed_event(event)

    (step,) = _saved_steps(collector)
    assert step["tool_name"] == _WEB_FETCH_TOOL
    assert step["evicted_file_ref"] == _STORED_COPY
