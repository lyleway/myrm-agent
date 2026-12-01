"""A search failure only the owner of the search configuration can fix is blamed on the configuration.

The web search tool raises its failures as search errors, not as ``ToolError``, so it cannot declare a category of its
own. The replan middleware answers the failed call first and gives its result ``config_or_auth``: the step is then an
owner-side fault with a name of its own and not the built-in search tool's failure, and the loaded skill is not charged
with a key it never held.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import NoReturn
from unittest.mock import MagicMock

import pytest
from langchain.agents.middleware.types import ToolCallRequest
from langchain_core.messages import ToolMessage

from myrm_agent_harness.agent.middlewares._session_context import isolated_terminal_errors
from myrm_agent_harness.agent.middlewares.replan_middleware import ReplanMiddleware, reset_replan_attempts
from myrm_agent_harness.agent.middlewares.tooling._skill_failure_tracking import _should_publish_skill_failure
from myrm_agent_harness.agent.streaming.tool_error_events import tool_error_events
from myrm_agent_harness.toolkits.web_search.core.exceptions import (
    AllQueriesFailedError,
    ErrorContext,
    SearchAPIError,
    SearchConfigError,
)

_SEARCH = "web_search_tool"
_QUERY = "today's top technology headline"

_OWNER_FIXABLE = pytest.mark.parametrize(
    "error",
    [
        pytest.param(SearchConfigError("search requires API key configuration", config_key="api_key"), id="no_key"),
        pytest.param(SearchConfigError.key_rejected("brave"), id="key_the_provider_refused"),
        pytest.param(SearchAPIError("the key was refused", ErrorContext(query=_QUERY, status_code=401)), id="http_401"),
        pytest.param(SearchAPIError("not allowed", ErrorContext(query=_QUERY, status_code=403)), id="http_403"),
        pytest.param(
            AllQueriesFailedError(
                "all queries failed", [(_QUERY, "401")], primary_context=ErrorContext(query=_QUERY, status_code=401)
            ),
            id="every_query_refused",
        ),
    ],
)

_ANYONES_TO_FIX = pytest.mark.parametrize(
    "error",
    [
        pytest.param(
            SearchAPIError("upstream error", ErrorContext(query=_QUERY, status_code=500, retryable=True)),
            id="provider_outage",
        ),
        pytest.param(
            SearchAPIError("slow down", ErrorContext(query=_QUERY, status_code=429, retryable=True)), id="rate_limited"
        ),
        pytest.param(AllQueriesFailedError("all queries failed", [(_QUERY, "timeout")]), id="every_query_timed_out"),
        pytest.param(ValueError("boom"), id="any_other_error"),
    ],
)


@pytest.fixture(autouse=True)
def _fresh_run() -> Iterator[None]:
    """A run of its own: the failure counters and the circuit breaker's registry start empty and end with the test."""
    reset_replan_attempts()
    with isolated_terminal_errors():
        yield
    reset_replan_attempts()


async def _failed_with(error: Exception) -> ToolMessage:
    """What the replan middleware answers when the search tool raises ``error``."""

    async def search(_: ToolCallRequest) -> NoReturn:
        raise error

    request = ToolCallRequest(
        tool_call={"name": _SEARCH, "args": {"questions": [_QUERY]}, "id": "call_search"},
        tool=MagicMock(),
        state={},
        runtime=MagicMock(),
    )
    answer = await ReplanMiddleware().awrap_tool_call(request, search)
    assert isinstance(answer, ToolMessage)
    return answer


@pytest.mark.asyncio
@_OWNER_FIXABLE
async def test_a_search_failure_only_the_configurations_owner_can_fix_carries_config_or_auth(error: Exception) -> None:
    answer = await _failed_with(error)

    assert answer.additional_kwargs == {"error_category": "config_or_auth"}
    assert type(answer.additional_kwargs["error_category"]) is str


@pytest.mark.asyncio
@_OWNER_FIXABLE
async def test_the_step_of_such_a_failure_is_an_owner_side_fault_with_its_own_name(error: Exception) -> None:
    step, *_ = tool_error_events(await _failed_with(error), _SEARCH, "msg_1")

    assert step["error_category"] == "config_or_auth"
    assert step["fault_side"] == "owner"


@pytest.mark.asyncio
@_ANYONES_TO_FIX
async def test_any_other_search_failure_stays_the_search_tools_own(error: Exception) -> None:
    answer = await _failed_with(error)
    step, *_ = tool_error_events(answer, _SEARCH, "msg_1")

    assert answer.additional_kwargs == {}
    assert "error_category" not in step
    assert step["fault_side"] == "harness_tool"


@pytest.mark.asyncio
async def test_a_key_the_provider_refused_is_not_the_loaded_skills_failure() -> None:
    answer = await _failed_with(SearchConfigError.key_rejected("brave"))

    assert not _should_publish_skill_failure(error_category=answer.additional_kwargs["error_category"], loop_kind=None)
