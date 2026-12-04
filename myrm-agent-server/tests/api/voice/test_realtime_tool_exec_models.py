"""Realtime tool-exec wire models: what a client may send and what the route may answer.

A browser's tool call carries arbitrary JSON arguments, and the answer is text, or ``None`` together with an ``error``.
The OpenAI Realtime and the Gemini Live clients share these models, so a handler that builds a non-text result has to
fail where the response is constructed instead of handing a client something it does not expect.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.api.voice.realtime import RealtimeToolExecRequest, RealtimeToolExecResponse


def test_request_accepts_nested_json_arguments() -> None:
    arguments: dict[str, object] = {"minutes_later": 5, "tags": ["a", {"b": None}], "flag": True}

    request = RealtimeToolExecRequest(tool_name="set_reminder", arguments=arguments)

    assert request.arguments == arguments


@pytest.mark.parametrize("result", ["done", ""])
def test_response_carries_text(result: str) -> None:
    assert RealtimeToolExecResponse(result=result).result == result


def test_response_carries_none_together_with_an_error() -> None:
    response = RealtimeToolExecResponse(result=None, error="Tool execution failed")

    assert response.result is None
    assert response.error == "Tool execution failed"


@pytest.mark.parametrize("result", [{"cancelled": True}, ["a"], 3, True])
def test_response_rejects_a_non_text_result(result: object) -> None:
    # A payload dict, not keyword arguments: the wrong type is the point of the case, and a typed call would need a
    # type-ignore that mypy demands and pyright reports as unused.
    with pytest.raises(ValidationError):
        RealtimeToolExecResponse.model_validate({"result": result})
