"""A run limit, from the tool call that reaches it to the events a person watching the run sees.

The shipped middleware stack is compiled into a real graph over a scripted model and every update the graph streams goes
through the stream layer's own ``process_updates_chunk``. The limit reaches the stream as a field on the result the replan
loop returns, or as the sentence LangChain's tool-call cap opens its result with. A step that rebuilds the result on the
way, or a tool that quotes either sentence in its own error, must not change what the person is told.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.tools import tool

from myrm_agent_harness.agent.middlewares._session_context import set_security_config
from myrm_agent_harness.agent.middlewares.replan_middleware import reset_replan_attempts
from myrm_agent_harness.agent.security.types import PIIAction, PrivacyPolicy
from myrm_agent_harness.agent.streaming.event_handlers import process_updates_chunk
from myrm_agent_harness.agent.streaming.types import AgentEventType
from myrm_agent_harness.agent.types import AgentRunStatistics, EngineParams
from tests.support.shipped_graph import shipped_agent, shipped_session, yolo_config

PHONE = "13812345678"
# A limit of 0 makes the first failure the one that exhausts the replan loop.
EXHAUSTED_AT_THE_FIRST_FAILURE = EngineParams(max_replan_attempts=0)


@tool
def flaky(reason: str) -> str:
    """Fail with *reason*."""
    raise RuntimeError(reason)


@tool
def step(n: int) -> str:
    """Succeed."""
    return f"step {n} done"


def _call(number: int, tool_name: str, **args: str | int) -> AIMessage:
    return AIMessage(content="", tool_calls=[{"id": f"call_{number}", "name": tool_name, "args": args}])


async def _events(script: list[AIMessage], engine: EngineParams) -> list[dict[str, object]]:
    reset_replan_attempts()  # a run opens the counters of its tools' failures before its graph streams
    _, agent = shipped_agent(script, [flaky, step], engine=engine)
    stats = AgentRunStatistics()
    events: list[dict[str, object]] = []
    async for chunk in agent.astream(
        {"messages": [HumanMessage(content="go")]}, {"recursion_limit": 200}, stream_mode="updates"
    ):
        events.extend([event async for event in process_updates_chunk(chunk, stats, "m1")])
    return events


def _limits(events: list[dict[str, object]]) -> list[str]:
    reached = AgentEventType.ENGINE_LIMIT_REACHED.value
    payloads = [event["data"] for event in events if event["type"] == reached]
    return [str(payload["limit_type"]) for payload in payloads if isinstance(payload, dict)]


def _error_steps(events: list[dict[str, object]]) -> list[dict[str, object]]:
    return [
        event
        for event in events
        if event["type"] == AgentEventType.TASKS_STEPS.value and event.get("status") == "error"
    ]


@pytest.fixture(autouse=True)
def _clean_session(tmp_path: Path) -> Iterator[None]:
    with shipped_session(tmp_path):
        yield


async def test_the_failure_that_exhausts_the_replan_loop_reports_the_limit() -> None:
    script = [_call(1, "flaky", reason="boom"), AIMessage(content="done")]

    events = await _events(script, EXHAUSTED_AT_THE_FIRST_FAILURE)

    assert _limits(events) == ["max_replan_attempts"]


async def test_the_failure_after_the_configured_replan_attempts_reports_the_limit() -> None:
    """The count of a tool's failures is kept from call to call, so a limit above the first failure is reached."""
    script = [_call(1, "flaky", reason="boom"), _call(2, "flaky", reason="boom"), AIMessage(content="done")]

    events = await _events(script, EngineParams(max_replan_attempts=1))

    assert _limits(events) == ["max_replan_attempts"]
    assert len(_error_steps(events)) == 2


async def test_the_limit_is_still_reported_when_the_privacy_policy_rewrites_the_failed_result() -> None:
    policy = PrivacyPolicy(enabled=True, s2_action=PIIAction.REDACT, s3_action=PIIAction.REDACT)
    set_security_config(yolo_config(policy))
    script = [_call(1, "flaky", reason=f"call {PHONE} failed"), AIMessage(content="done")]

    events = await _events(script, EXHAUSTED_AT_THE_FIRST_FAILURE)

    assert _limits(events) == ["max_replan_attempts"]
    shown = [str(step_event["error"]) for step_event in _error_steps(events)]
    shown += [str(event["data"]) for event in events if event["type"] == AgentEventType.ENGINE_LIMIT_REACHED.value]
    assert len(shown) == 2
    assert PHONE not in str(shown)


async def test_the_call_that_goes_over_the_tool_call_cap_reports_the_limit() -> None:
    script = [_call(1, "step", n=1), _call(2, "step", n=2), _call(3, "step", n=3), AIMessage(content="done")]

    events = await _events(script, EngineParams(max_tool_calls=2))

    assert _limits(events) == ["max_tool_calls"]


async def test_the_call_the_tool_call_cap_refused_is_a_spent_budget_not_a_broken_tool() -> None:
    """The refused call's step names the category and no fault side; the limit event stays the pipeline's."""
    script = [_call(1, "step", n=1), _call(2, "step", n=2), _call(3, "step", n=3), AIMessage(content="done")]

    events = await _events(script, EngineParams(max_tool_calls=2))

    (refused,) = _error_steps(events)
    assert refused["error_category"] == "tool_call_limit"
    assert refused["fault_side"] == "unknown"
    (limit,) = [event["data"] for event in events if event["type"] == AgentEventType.ENGINE_LIMIT_REACHED.value]
    assert isinstance(limit, dict)
    assert limit["fault_side"] == "harness_pipeline"


@pytest.mark.parametrize(
    "error",
    [
        "E  assert 'max_replan_attempts exceeded' in output",
        "E  assert text == \"Tool call limit exceeded. Do not call 'x' again.\"",
    ],
    ids=["replan_sentence", "tool_call_cap_sentence"],
)
async def test_a_tool_that_quotes_a_limit_sentence_in_its_first_failure_reports_no_limit(error: str) -> None:
    script = [_call(1, "flaky", reason=error), AIMessage(content="done")]

    events = await _events(script, EngineParams())

    assert _limits(events) == []
    (failed,) = _error_steps(events)
    assert "error_category" not in failed
    assert failed["fault_side"] == "harness_tool"
