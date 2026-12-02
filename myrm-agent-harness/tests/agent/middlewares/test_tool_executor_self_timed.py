"""A tool that keeps its own clock and retry gets no deadline from the executor and is run once.

A delegated agent's turn limit stands still while a person decides on one of its permission requests, and the
delegation retries a transient failure itself; a subagent runs for the time of its own configuration. A wall-clock
deadline of the executor would cut work that is in order, and the retry would run the delegated agent's whole task a
second time. Every other tool keeps its deadline and retry.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Iterator
from unittest.mock import MagicMock, patch

import pytest
from langchain_core.messages import ToolMessage

from myrm_agent_harness.agent.errors.tool_error_category import ToolErrorCategory
from myrm_agent_harness.agent.middlewares.tooling import tool_executor
from myrm_agent_harness.agent.middlewares.tooling._tool_helpers import is_self_timed
from myrm_agent_harness.agent.middlewares.tooling.tool_executor import execute_with_retry
from myrm_agent_harness.utils.errors import ToolError
from myrm_agent_harness.utils.runtime.cancellation import CancellationToken, set_cancel_token

DELEGATIONS = ("invoke_acp_agent_tool", "delegate_task_tool")
each_delegation = pytest.mark.parametrize("delegation", DELEGATIONS)
# What the executor would give any other tool, shrunk so that a test does not wait for it.
DEADLINE_S = 0.05
CALL_S = 0.3
GRACE_S = 0.5


def _request(tool_name: str) -> MagicMock:
    request = MagicMock()
    request.tool_call = {"name": tool_name, "id": "tc_1"}
    return request


@pytest.fixture(autouse=True)
def _executor(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(tool_executor, "get_tool_timeout", lambda name, args: DEADLINE_S)
    monkeypatch.setattr(tool_executor, "_STOP_GRACE_S", GRACE_S)
    with patch.object(tool_executor, "get_event_logger", return_value=None):
        yield


class _Call:
    """A call that works for ``seconds``, then answers or fails; it counts the times the executor started it."""

    def __init__(self, tool_name: str, *, failure: Exception | None = None, seconds: float = CALL_S) -> None:
        self.tool_name = tool_name
        self.failure = failure
        self.seconds = seconds
        self.started = 0
        self.cancelled = False

    async def __call__(self, _request: object) -> ToolMessage:
        self.started += 1
        try:
            await asyncio.sleep(self.seconds)
        except asyncio.CancelledError:
            self.cancelled = True
            raise
        if self.failure is not None:
            raise self.failure
        return ToolMessage(content="done", name=self.tool_name, tool_call_id="tc_1")


@pytest.mark.asyncio
@each_delegation
async def test_a_self_timed_call_that_outlasts_the_deadline_other_tools_get_completes_in_one_attempt(
    delegation: str,
) -> None:
    call = _Call(delegation)

    result = await execute_with_retry(_request(delegation), call, delegation, "tc_1", allowed_domains=None)

    assert isinstance(result, ToolMessage)
    assert result.content == "done"
    assert call.started == 1


@pytest.mark.asyncio
async def test_the_same_call_under_another_tool_name_is_still_cut_at_the_deadline_and_retried() -> None:
    call = _Call("web_fetch")

    with (
        patch.object(tool_executor, "_backoff_sleep", return_value=None),
        pytest.raises(ToolError, match="timed out after 2 attempts"),
    ):
        await execute_with_retry(_request("web_fetch"), call, "web_fetch", "tc_1", allowed_domains=None)

    assert call.started == 2


@pytest.mark.asyncio
@each_delegation
@pytest.mark.parametrize("failure", [ConnectionError("reset"), TimeoutError()], ids=["transient-error", "timeout"])
async def test_a_self_timed_call_that_fails_is_not_run_again(delegation: str, failure: Exception) -> None:
    call = _Call(delegation, failure=failure)

    with patch.object(tool_executor, "_backoff_sleep", return_value=None), pytest.raises(type(failure)):
        await execute_with_retry(_request(delegation), call, delegation, "tc_1", allowed_domains=None)

    assert call.started == 1


@pytest.mark.asyncio
@each_delegation
async def test_a_stop_still_ends_a_self_timed_call_that_never_looks_at_it(delegation: str) -> None:
    token = CancellationToken("req-1")
    set_cancel_token(token)
    call = _Call(delegation, seconds=30)

    async def stop_soon() -> None:
        await asyncio.sleep(0.05)
        token.cancel()

    stopper = asyncio.create_task(stop_soon())
    started = time.monotonic()
    try:
        result = await execute_with_retry(_request(delegation), call, delegation, "tc_1", allowed_domains=None)
    finally:
        await stopper
        set_cancel_token(None)

    # The stop and its grace period end the call; the executor holds no deadline that could.
    assert time.monotonic() - started < GRACE_S + 1.5
    assert (call.started, call.cancelled) == (1, True)
    assert isinstance(result, ToolMessage)
    assert result.additional_kwargs["error_category"] == ToolErrorCategory.TOOL_CANCELLED


@pytest.mark.parametrize(
    "tool_name",
    [
        "bash_code_execute_tool",
        "bash_process_tool",
        "browser_navigate_tool",
        "mcp_custom_tool",
        "web_fetch_tool",
        # A wait is asked for at most 120 s, which two runs under the executor's 60 s deadline cover.
        "subagent_control_tool",
        "image_tool",
        "file_read_tool",
    ],
)
def test_only_the_delegation_tools_are_self_timed(tool_name: str) -> None:
    assert not is_self_timed(tool_name)
    assert all(is_self_timed(name) for name in DELEGATIONS)
