"""Stop reasons of a run: the stored one, and the ones a status and an error text give (app.api.runs.stop_reason)."""

from __future__ import annotations

import pytest

from app.api.runs.stop_reason import (
    extract_stop_reason_from_metadata,
    stop_reason_from_error,
)


def test_extract_stop_reason_from_metadata() -> None:
    metadata: dict[str, object] = {
        "stopReason": {
            "code": "iteration_limit_reached",
            "category": "limit",
            "message": "Iteration limit reached (50 iterations / 50 nodes)",
            "detail": {"limit": 50, "nodes_completed": 50},
        }
    }

    stop_reason = extract_stop_reason_from_metadata(metadata)

    assert stop_reason is not None
    assert stop_reason["code"] == "iteration_limit_reached"
    assert stop_reason["category"] == "limit"


def test_a_timed_out_run_keeps_its_text_and_gets_a_default_without_one() -> None:
    with_text = stop_reason_from_error("execution timed out after 30s", "timed_out")
    without_text = stop_reason_from_error("  ", "timed_out")

    assert with_text is not None
    assert (with_text["code"], with_text["message"]) == ("timed_out", "execution timed out after 30s")
    assert without_text is not None
    assert (without_text["code"], without_text["message"]) == ("timed_out", "Execution timed out")


def test_a_cancelled_run_is_a_user_cancel() -> None:
    stop_reason = stop_reason_from_error(None, "cancelled")

    assert stop_reason is not None
    assert (stop_reason["code"], stop_reason["category"], stop_reason["message"]) == (
        "user_cancelled",
        "cancelled",
        "Run cancelled",
    )


def test_a_failed_run_without_an_error_text_has_no_stop_reason() -> None:
    assert stop_reason_from_error(None, "error") is None
    assert stop_reason_from_error("  ", "error") is None


@pytest.mark.parametrize(
    "error",
    [
        "boom",
        "Tool call limit exceeded (max_tool_calls=1)",
        "max_replan_attempts exceeded",
        "HTTP 429 from the provider: Tool call limit exceeded for this key",
    ],
)
def test_an_error_text_is_a_plain_error_and_never_an_engine_limit(error: str) -> None:
    """A tool or an upstream error can quote a limit sentence; a real limit arrives as a stored stopReason."""
    stop_reason = stop_reason_from_error(error, "error")

    assert stop_reason is not None
    assert (stop_reason["code"], stop_reason["category"], stop_reason["message"]) == ("error", "error", error)
