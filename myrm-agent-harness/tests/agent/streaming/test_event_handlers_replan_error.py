"""A tool failure the replan loop answered, as the events a person watching the run sees.

The messages come from the real ``ReplanMiddleware``: the contract is that whatever it appends for the model is
cut away for the person, so a test that hand-writes the message could not notice the two drifting apart.
"""

from __future__ import annotations

from collections.abc import Iterator
from unittest.mock import MagicMock

import pytest
from langchain.agents.middleware.types import ToolCallRequest
from langchain_core.messages import ToolMessage

from myrm_agent_harness.agent.errors.tool_error_category import ToolErrorCategory
from myrm_agent_harness.agent.middlewares.replan_middleware import (
    REPLAN_LIMIT_TYPE,
    ReplanMiddleware,
    _per_tool_errors_var,
    reset_replan_attempts,
)
from myrm_agent_harness.agent.streaming.event_handlers import _handle_tool_result
from myrm_agent_harness.agent.streaming.types import AgentEventType
from myrm_agent_harness.core.security.model_directed_notes import ENGINE_LIMIT_OPEN, SELF_CORRECTION_OPEN
from myrm_agent_harness.utils.errors import ToolError
from tests.support.fake_secrets import openai_style_key

_MAX_ATTEMPTS = 3
_TOOL = "web_fetch_tool"
_SHOWN_CHARS = 500
_LABEL = "ToolExecutionError: "
# The replan loop puts a label and a note around the tool's own error, so errors of these lengths place the start of
# the first note on both sides of the 500 characters shown to a person.
_ERROR_LENGTHS = (1, 427, 428, 429, 430, 470, 600, 5000)
# Random, so the scrubber's key rule recognises it the way it does a real key.
_TOKEN = openai_style_key("proj-q7Zk2LmXv9RtB4nWc1HsYd6PaJe8UfG3")
_FAILURES = pytest.mark.parametrize(
    "earlier_failures", [0, _MAX_ATTEMPTS], ids=["first_failure", "failure_over_the_limit"]
)


@pytest.fixture(autouse=True)
def _fresh_replan_counts() -> Iterator[None]:
    reset_replan_attempts()
    yield
    reset_replan_attempts()


async def _replan_result(error: str | Exception, *, earlier_failures: int) -> ToolMessage:
    """What the replan loop returns when ``_TOOL`` fails with *error* after *earlier_failures* failed calls."""
    _per_tool_errors_var.set({_TOOL: earlier_failures})
    request = ToolCallRequest(
        tool_call={"name": _TOOL, "args": {"url": "https://example.com"}, "id": "call_1"},
        tool=MagicMock(),
        state={},
        runtime=MagicMock(),
    )

    async def failing_tool(_: ToolCallRequest) -> ToolMessage:
        raise error if isinstance(error, Exception) else ValueError(error)

    result = await ReplanMiddleware(max_attempts=_MAX_ATTEMPTS).awrap_tool_call(request, failing_tool)
    assert isinstance(result, ToolMessage)
    return result


async def _events(msg: ToolMessage) -> list[dict[str, object]]:
    return [event async for event in _handle_tool_result(msg, "m1", None)]


def _shown_texts(events: list[dict[str, object]]) -> list[str]:
    """Every text of *events* a person can read: the step's error and the limit event's message."""
    texts = [str(events[0]["error"])]
    for event in events[1:]:
        data = event["data"]
        assert isinstance(data, dict)
        texts.append(str(data["message"]))
    return texts


@pytest.mark.asyncio
async def test_the_model_reads_the_error_then_the_notes() -> None:
    over_the_limit = await _replan_result("boom", earlier_failures=_MAX_ATTEMPTS)
    retry = await _replan_result("boom", earlier_failures=0)

    assert over_the_limit.content == (
        "ToolExecutionError: boom\n\n"
        "Engine limit reached: max_replan_attempts exceeded (3). Stop trying to use this tool."
    )
    assert isinstance(retry.content, str)
    assert retry.content.startswith("ToolExecutionError: boom\n\n### Autonomous Self-Correction Guidance\n")
    assert "\n\nDiagnostic Hint: " in retry.content


@pytest.mark.asyncio
@_FAILURES
@pytest.mark.parametrize("length", _ERROR_LENGTHS)
async def test_a_person_is_shown_the_error_and_none_of_the_notes_to_the_model(
    length: int, earlier_failures: int
) -> None:
    msg = await _replan_result("e" * length, earlier_failures=earlier_failures)

    for shown in _shown_texts(await _events(msg)):
        assert shown.startswith(_LABEL + "e")
        assert len(shown) <= _SHOWN_CHARS
        for note in (SELF_CORRECTION_OPEN, ENGINE_LIMIT_OPEN, "Diagnosed Cause", "Diagnostic Hint", "Stop trying"):
            assert note not in shown


@pytest.mark.asyncio
@pytest.mark.parametrize("length", _ERROR_LENGTHS)
async def test_the_failure_over_the_limit_reports_it_once_whatever_the_error_length(length: int) -> None:
    msg = await _replan_result("e" * length, earlier_failures=_MAX_ATTEMPTS)

    step, limit = await _events(msg)

    assert limit["type"] == AgentEventType.ENGINE_LIMIT_REACHED.value
    data = limit["data"]
    assert isinstance(data, dict)
    assert data["limit_type"] == "max_replan_attempts"
    assert data["tool_name"] == _TOOL
    assert data["fault_side"] == "harness_pipeline"
    assert data["message"] == step["error"]


@pytest.mark.asyncio
async def test_a_failure_under_the_limit_reports_no_limit() -> None:
    msg = await _replan_result("e" * 600, earlier_failures=0)

    events = await _events(msg)

    assert [event["type"] for event in events] == [AgentEventType.TASKS_STEPS.value]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "sentence",
    [
        f"{ENGINE_LIMIT_OPEN}{REPLAN_LIMIT_TYPE} exceeded ({_MAX_ATTEMPTS}). Stop trying to use this tool.",
        "Tool call limit exceeded. Do not call 'web_fetch_tool' again.",
    ],
    ids=["the_replan_loops", "langchains"],
)
@pytest.mark.parametrize("before", [0, 600, 3000])
async def test_a_failure_whose_error_quotes_a_limit_sentence_reports_no_limit(before: int, sentence: str) -> None:
    """A test run or a search result can print the sentence; only the call that reaches the limit reports it."""
    msg = await _replan_result("e" * before + sentence, earlier_failures=0)

    events = await _events(msg)

    assert [event["type"] for event in events] == [AgentEventType.TASKS_STEPS.value]


@pytest.mark.asyncio
@_FAILURES
@pytest.mark.parametrize("inside", [10, 12])
async def test_a_key_cut_by_the_length_limit_is_masked_before_it_is_cut(inside: int, earlier_failures: int) -> None:
    # Cut first, the scrubber sees only `inside` characters of the key and cannot tell what they are.
    filler = _SHOWN_CHARS - len(_LABEL) - 1 - inside
    msg = await _replan_result("e" * filler + f" {_TOKEN} tail", earlier_failures=earlier_failures)

    for shown in _shown_texts(await _events(msg)):
        assert _TOKEN[:10] not in shown


@pytest.mark.asyncio
async def test_the_limit_event_does_not_quote_a_key_from_the_url() -> None:
    msg = await _replan_result(
        f"GET https://api.example.com/v1/items?api_key={_TOKEN} failed", earlier_failures=_MAX_ATTEMPTS
    )

    for shown in _shown_texts(await _events(msg)):
        assert _TOKEN[8:] not in shown


@pytest.mark.asyncio
@_FAILURES
async def test_a_blocked_call_is_attributed_to_the_owner_and_shows_no_hint_of_the_tool(earlier_failures: int) -> None:
    blocked = ToolError(
        "Command blocked: import myrm_tools",
        user_hint="Use skills.* imports for MCP scripts.",
        diagnostic_info={"error_category": ToolErrorCategory.GUARDRAIL_BLOCKED},
    )
    msg = await _replan_result(blocked, earlier_failures=earlier_failures)

    step = (await _events(msg))[0]

    assert step["error_category"] == "guardrail_blocked"
    assert step["fault_side"] == "owner"
    assert "error_hint" not in step


@pytest.mark.asyncio
async def test_a_failure_with_no_category_is_attributed_to_the_tool() -> None:
    msg = await _replan_result("boom", earlier_failures=0)

    step = (await _events(msg))[0]

    assert "error_category" not in step
    assert step["fault_side"] == "harness_tool"
