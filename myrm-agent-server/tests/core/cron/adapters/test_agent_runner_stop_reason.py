"""Stop-reason extraction tests for cron agent runner stream accumulation."""

from __future__ import annotations

import pytest

from app.core.cron.adapters.agent_runner.stream import _StreamAccumulator
from app.core.cron.adapters.agent_runner.support import _derive_stop_reason_from_event


def test_derive_iteration_limit_stop_reason() -> None:
    reason = _derive_stop_reason_from_event(
        {
            "type": "iteration_limit_reached",
            "data": {
                "limit": 50,
                "nodes_completed": 50,
            },
        }
    )
    assert reason is not None
    assert reason["code"] == "iteration_limit_reached"
    assert reason["category"] == "limit"


def test_derive_engine_limit_stop_reason_from_the_event() -> None:
    detail = {
        "limit_type": "max_tool_calls",
        "tool_name": "web_search",
        "message": "Tool call limit exceeded (max_tool_calls=1)",
        "fault_side": "harness_pipeline",
    }

    reason = _derive_stop_reason_from_event({"type": "engine_limit_reached", "data": detail})

    assert reason == {
        "code": "engine_limit_reached",
        "category": "limit",
        "message": "Tool call limit exceeded (max_tool_calls=1)",
        "detail": detail,
    }


@pytest.mark.parametrize(
    "error",
    [
        "Tool call limit exceeded (max_tool_calls=1)",
        "HTTP 429 from the provider: Tool call limit exceeded for this key",
    ],
)
def test_a_failed_tool_step_is_not_an_engine_limit_whatever_its_text_says(error: str) -> None:
    """The step of a real limit is followed by the typed event; a tool's own error text can quote the sentence."""
    assert _derive_stop_reason_from_event({"type": "tasks_steps", "status": "error", "error": error}) is None


def test_derive_iteration_limit_stop_reason_from_the_step_that_reports_it() -> None:
    reason = _derive_stop_reason_from_event(
        {
            "type": "tasks_steps",
            "step_key": "iteration_limit_reached",
            "data": [{"text": " 50 iterations / 50 nodes "}],
        }
    )
    assert reason == {
        "code": "iteration_limit_reached",
        "category": "limit",
        "message": "Iteration limit reached (50 iterations / 50 nodes)",
    }


def test_accumulator_persists_highest_priority_stop_reason() -> None:
    acc = _StreamAccumulator()
    acc.set_stop_reason(
        {
            "code": "error",
            "category": "error",
            "message": "unknown failure",
        }
    )
    acc.set_stop_reason(
        {
            "code": "iteration_limit_reached",
            "category": "limit",
            "message": "Iteration limit reached",
        }
    )
    result = acc.to_result(model="test-model")
    assert result.metadata is not None
    stop_reason = result.metadata.get("stopReason")
    assert isinstance(stop_reason, dict)
    assert stop_reason.get("code") == "iteration_limit_reached"


def test_accumulator_keeps_a_stronger_stop_reason_over_a_later_weaker_one() -> None:
    acc = _StreamAccumulator()
    acc.set_stop_reason({"code": "iteration_limit_reached", "category": "limit", "message": "Iteration limit reached"})
    acc.set_stop_reason({"code": "error", "category": "error", "message": "late failure"})
    acc.set_stop_reason({"code": "  "})

    assert acc.stop_reason is not None
    assert acc.stop_reason["code"] == "iteration_limit_reached"


def test_accumulator_answer_drops_the_segment_a_recovery_restarts() -> None:
    acc = _StreamAccumulator()
    for event in (
        {"type": "message", "data": "Let me check. "},
        {"type": "tool_start"},
        {"type": "message", "data": "The capital of France is Pa"},
        {"type": "status", "step_key": "model_failover", "restart": True},
        {"type": "message", "data": "Paris."},
    ):
        acc.answer.feed(event)

    assert acc.to_result().output == "Let me check. Paris."
