"""Test replan_middleware.py."""

from collections.abc import Awaitable, Callable, Iterator
from typing import NoReturn, cast
from unittest.mock import MagicMock, patch

import pytest
from langchain.agents.middleware.types import ToolCallRequest
from langchain_core.messages import ToolCall, ToolMessage
from langgraph.types import Command, Interrupt

from myrm_agent_harness.agent.errors.tool_error_category import ToolErrorCategory
from myrm_agent_harness.agent.middlewares.replan_middleware import (
    ENGINE_LIMIT_KWARG,
    REPLAN_LIMIT_TYPE,
    ReplanMiddleware,
    _per_tool_errors_var,
    get_replan_error_summary,
    reset_replan_attempts,
)
from myrm_agent_harness.agent.middlewares.tooling._skill_failure_tracking import _should_publish_skill_failure
from myrm_agent_harness.utils.errors import ToolError


@pytest.fixture(autouse=True)
def reset_attempts() -> Iterator[None]:
    reset_replan_attempts()
    yield
    reset_replan_attempts()


@pytest.fixture
def middleware() -> ReplanMiddleware:
    return ReplanMiddleware()


def test_graph_node_name_is_fixed(middleware: ReplanMiddleware) -> None:
    assert middleware.name == "replan_middleware"


@pytest.mark.asyncio
async def test_awrap_tool_call_success(middleware: ReplanMiddleware) -> None:
    """Test that awrap_tool_call returns handler result on success."""
    request = ToolCallRequest(
        tool_call={"name": "test_tool", "args": {}, "id": "call_1"},
        tool=MagicMock(),
        state={},
        runtime=MagicMock(),
    )
    expected_message = ToolMessage(content="success", name="test_tool", tool_call_id="call_1")

    async def handler(req: ToolCallRequest) -> ToolMessage:
        return expected_message

    result = await middleware.awrap_tool_call(request, handler)
    assert result == expected_message


@pytest.mark.asyncio
async def test_awrap_tool_call_propagates_graph_interrupt(middleware: ReplanMiddleware) -> None:
    """GraphInterrupt from HITL tools (e.g. ask_question_tool) must not be swallowed."""
    from langgraph.errors import GraphInterrupt

    request = ToolCallRequest(
        tool_call={"name": "ask_question_tool", "args": {}, "id": "call_clarify"},
        tool=MagicMock(),
        state={},
        runtime=MagicMock(),
    )

    async def handler(req: ToolCallRequest) -> NoReturn:
        raise GraphInterrupt([Interrupt(value="clarification")])

    with pytest.raises(GraphInterrupt):
        await middleware.awrap_tool_call(request, handler)


@pytest.mark.asyncio
@patch("myrm_agent_harness.agent.security.guards.loop_guard.suggestions.core.get_tool_suggestion")
async def test_awrap_tool_call_catches_error(mock_get_suggestion: MagicMock, middleware: ReplanMiddleware) -> None:
    """Test that awrap_tool_call catches exceptions and returns a Replan ToolMessage."""
    mock_get_suggestion.return_value = "Try checking the permissions."

    request = ToolCallRequest(
        tool_call={
            "name": "bash_code_execute_tool",
            "args": {"command": "ls /root"},
            "id": "call_err_1",
        },
        tool=MagicMock(),
        state={},
        runtime=MagicMock(),
    )

    async def handler(req: ToolCallRequest) -> NoReturn:
        raise ValueError("Permission denied")

    result = await middleware.awrap_tool_call(request, handler)

    assert isinstance(result, ToolMessage)
    assert result.name == "bash_code_execute_tool"
    assert result.tool_call_id == "call_err_1"
    assert result.status == "error"
    assert "ToolExecutionError: Permission denied" in result.content
    assert "Diagnostic Hint: Try checking the permissions." in result.content
    mock_get_suggestion.assert_called_once_with("bash_code_execute_tool")


@pytest.mark.asyncio
@patch("myrm_agent_harness.agent.security.guards.loop_guard.suggestions.core.get_tool_suggestion")
async def test_awrap_tool_call_empty_args(mock_get_suggestion: MagicMock, middleware: ReplanMiddleware) -> None:
    """Test error handling when tool_call args is an empty dict."""
    mock_get_suggestion.return_value = "Check docs."

    request = ToolCallRequest(
        tool_call={"name": "file_read", "args": {}, "id": "call_empty_1"},
        tool=MagicMock(),
        state={},
        runtime=MagicMock(),
    )

    async def handler(req: ToolCallRequest) -> NoReturn:
        raise FileNotFoundError("No such file")

    result = await middleware.awrap_tool_call(request, handler)

    assert isinstance(result, ToolMessage)
    assert result.status == "error"
    assert "ToolExecutionError: No such file" in result.content
    assert "Diagnostic Hint:" in result.content


@pytest.mark.asyncio
@patch("myrm_agent_harness.agent.security.guards.loop_guard.suggestions.core.get_tool_suggestion")
async def test_awrap_tool_call_missing_name(mock_get_suggestion: MagicMock, middleware: ReplanMiddleware) -> None:
    """Test handling when tool_call lacks 'name' key."""
    mock_get_suggestion.return_value = "Generic recovery."

    request = ToolCallRequest(
        tool_call=cast("ToolCall", {"args": {"x": 1}, "id": "call_no_name"}),
        tool=MagicMock(),
        state={},
        runtime=MagicMock(),
    )

    async def handler(req: ToolCallRequest) -> NoReturn:
        raise RuntimeError("Something broke")

    result = await middleware.awrap_tool_call(request, handler)
    assert isinstance(result, ToolMessage)
    assert result.name == "unknown"
    assert "ToolExecutionError" in result.content


@pytest.mark.asyncio
async def test_awrap_tool_call_no_exception(middleware: ReplanMiddleware) -> None:
    """Test that successful handler returns result as-is (no error wrapping)."""
    request = ToolCallRequest(
        tool_call={"name": "test_tool", "args": {"query": "hello"}, "id": "call_ok"},
        tool=MagicMock(),
        state={},
        runtime=MagicMock(),
    )

    expected = ToolMessage(content="result data", name="test_tool", tool_call_id="call_ok")

    async def handler(req: ToolCallRequest) -> ToolMessage:
        return expected

    _per_tool_errors_var.set({"test_tool": 2})
    result = await middleware.awrap_tool_call(request, handler)
    assert result is expected
    assert "test_tool" not in get_replan_error_summary()


@pytest.mark.asyncio
async def test_awrap_tool_call_exceeds_max_attempts(middleware: ReplanMiddleware) -> None:
    """Test that awrap_tool_call returns engine limit reached message when max attempts exceeded."""
    middleware.max_attempts = 2
    _per_tool_errors_var.set({"bash_code_execute_tool": 2})

    request = ToolCallRequest(
        tool_call={
            "name": "bash_code_execute_tool",
            "args": {"command": "ls"},
            "id": "call_err_limit",
        },
        tool=MagicMock(),
        state={},
        runtime=MagicMock(),
    )

    async def handler(req: ToolCallRequest) -> NoReturn:
        raise ValueError("Permission denied")

    result = await middleware.awrap_tool_call(request, handler)

    assert isinstance(result, ToolMessage)
    assert result.name == "bash_code_execute_tool"
    assert result.tool_call_id == "call_err_limit"
    assert result.status == "error"
    assert "Engine limit reached: max_replan_attempts exceeded" in result.content
    # The stream reads the limit from this field, so the wire value is pinned here.
    assert result.additional_kwargs[ENGINE_LIMIT_KWARG] == "max_replan_attempts" == REPLAN_LIMIT_TYPE
    assert get_replan_error_summary()["bash_code_execute_tool"] == 3


@pytest.mark.asyncio
@patch("myrm_agent_harness.agent.security.guards.loop_guard.suggestions.core.get_tool_suggestion")
async def test_per_tool_counting_isolation(mock_get_suggestion: MagicMock, middleware: ReplanMiddleware) -> None:
    """Verify that a success on tool_a does NOT reset tool_b's error count."""
    mock_get_suggestion.return_value = "Check syntax."
    middleware.max_attempts = 3

    _per_tool_errors_var.set({"bash_code_execute_tool": 3})

    success_request = ToolCallRequest(
        tool_call={"name": "skill_select_tool", "args": {}, "id": "call_ok"},
        tool=MagicMock(),
        state={},
        runtime=MagicMock(),
    )

    async def ok_handler(req: ToolCallRequest) -> ToolMessage:
        return ToolMessage(content="ok", name="skill_select_tool", tool_call_id="call_ok")

    await middleware.awrap_tool_call(success_request, ok_handler)
    assert get_replan_error_summary().get("bash_code_execute_tool") == 3

    fail_request = ToolCallRequest(
        tool_call={
            "name": "bash_code_execute_tool",
            "args": {"command": "echo"},
            "id": "call_f",
        },
        tool=MagicMock(),
        state={},
        runtime=MagicMock(),
    )

    async def fail_handler(req: ToolCallRequest) -> NoReturn:
        raise SyntaxError("bad code")

    result = await middleware.awrap_tool_call(fail_request, fail_handler)
    assert get_replan_error_summary()["bash_code_execute_tool"] == 4
    assert isinstance(result, ToolMessage)
    assert "Engine limit reached" in result.content


@pytest.mark.asyncio
async def test_error_text_is_sent_once_with_the_diagnosis_and_the_hint(middleware: ReplanMiddleware) -> None:
    """The result is re-sent with every later request, so the error (and its traceback) must not repeat."""
    marker = "UNIQUE-MARKER-4f1c"
    request = ToolCallRequest(
        tool_call={"name": "bash_code_execute_tool", "args": {"command": "print(1)"}, "id": "call_once"},
        tool=MagicMock(),
        state={},
        runtime=MagicMock(),
    )

    async def handler(req: ToolCallRequest) -> NoReturn:
        raise ValueError(f"Missing required argument(s): name. {marker}\nTraceback (most recent call last):\n  File x")

    result = await middleware.awrap_tool_call(request, handler)

    assert isinstance(result, ToolMessage)
    assert isinstance(result.content, str)
    assert result.content.startswith("ToolExecutionError: Missing required argument(s): name.")
    assert result.content.count(marker) == 1
    assert "## Error Recovery Context" not in result.content
    assert "### Autonomous Self-Correction Guidance" in result.content
    assert "**Diagnosed Cause**" in result.content
    assert "Diagnostic Hint:" in result.content


def _failing_request(name: str = "bash_code_execute_tool") -> ToolCallRequest:
    return ToolCallRequest(
        tool_call={"name": name, "args": {"command": "ls"}, "id": "call_cat"},
        tool=MagicMock(),
        state={},
        runtime=MagicMock(),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("earlier_failures", "limit"),
    [(0, {}), (3, {ENGINE_LIMIT_KWARG: REPLAN_LIMIT_TYPE})],
    ids=["first_failure", "failure_over_the_limit"],
)
async def test_the_result_carries_the_category_a_tool_error_declares(
    middleware: ReplanMiddleware, earlier_failures: int, limit: dict[str, str]
) -> None:
    """The executor attaches it, but this middleware answers the call first; the tool's own hint is not attached."""
    _per_tool_errors_var.set({"bash_code_execute_tool": earlier_failures})
    blocked = ToolError(
        "Command blocked: import myrm_tools",
        user_hint="Use skills.* imports for MCP scripts.",
        diagnostic_info={"error_category": ToolErrorCategory.GUARDRAIL_BLOCKED},
    )

    async def handler(req: ToolCallRequest) -> NoReturn:
        raise blocked

    result = await middleware.awrap_tool_call(_failing_request(), handler)

    assert isinstance(result, ToolMessage)
    assert result.additional_kwargs == {"error_category": "guardrail_blocked", **limit}
    assert type(result.additional_kwargs["error_category"]) is str


@pytest.mark.asyncio
async def test_a_category_declared_as_plain_text_is_carried(middleware: ReplanMiddleware) -> None:
    async def handler(req: ToolCallRequest) -> NoReturn:
        raise ToolError("boom", diagnostic_info={"error_category": "benchmark_blocked"})

    result = await middleware.awrap_tool_call(_failing_request(), handler)

    assert isinstance(result, ToolMessage)
    assert result.additional_kwargs == {"error_category": "benchmark_blocked"}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "category",
    [ToolErrorCategory.NONZERO_EXIT, ToolErrorCategory.NETWORK_BLOCKED, ToolErrorCategory.TIMEOUT, "unknown"],
    ids=["nonzero_exit", "network_blocked", "timeout", "unknown_as_text"],
)
async def test_a_failed_command_carries_no_category_so_it_gets_no_badge(
    middleware: ReplanMiddleware, category: str
) -> None:
    async def handler(req: ToolCallRequest) -> NoReturn:
        raise ToolError("exit 1", diagnostic_info={"error_category": category})

    result = await middleware.awrap_tool_call(_failing_request(), handler)

    assert isinstance(result, ToolMessage)
    assert result.additional_kwargs == {}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "error",
    [
        ValueError("boom"),
        ToolError("boom"),
        ToolError("boom", diagnostic_info={"error_category": ""}),
        ToolError("boom", diagnostic_info={"error_category": "version_conflict"}),
    ],
    ids=["other_exception", "no_category", "empty_category", "category_the_front_end_has_no_name_for"],
)
async def test_a_failure_without_a_named_category_carries_none(middleware: ReplanMiddleware, error: Exception) -> None:
    async def handler(req: ToolCallRequest) -> NoReturn:
        raise error

    result = await middleware.awrap_tool_call(_failing_request(), handler)

    assert isinstance(result, ToolMessage)
    assert result.additional_kwargs == {}


@pytest.mark.asyncio
async def test_a_call_a_guardrail_blocked_is_not_the_loaded_skills_failure(middleware: ReplanMiddleware) -> None:
    """The interceptor reads the category off the result, so a blocked call is not counted against the skill."""
    from myrm_agent_harness.agent.middlewares.tooling.tool_interceptor_middleware import tool_interceptor_middleware

    async def tool(_: ToolCallRequest) -> NoReturn:
        raise ToolError(
            "Command blocked: import myrm_tools",
            diagnostic_info={"error_category": ToolErrorCategory.GUARDRAIL_BLOCKED},
        )

    async def through_replan(request: ToolCallRequest) -> ToolMessage | Command[object]:
        return await middleware.awrap_tool_call(request, tool)

    async def guards_not_under_test(
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], Awaitable[ToolMessage | Command[object]]],
    ) -> ToolMessage | Command[object]:
        return await handler(request)

    interceptor = "myrm_agent_harness.agent.middlewares.tooling.tool_interceptor_middleware"
    with (
        patch(f"{interceptor}._tool_interceptor_middleware_inner", new=guards_not_under_test),
        patch(f"{interceptor}._track_skill_execution") as track,
    ):
        await tool_interceptor_middleware.awrap_tool_call(_failing_request(), through_replan)

    reported = track.call_args.kwargs
    assert reported["success"] is False
    assert reported["error_category"] == "guardrail_blocked"
    assert not _should_publish_skill_failure(error_category=reported["error_category"], loop_kind=None)
