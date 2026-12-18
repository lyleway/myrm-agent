"""Dynamic Replan Loop Middleware.

Acts as a ReplanNode that catches ToolExecutionErrors and feeds them back
to the LLM for self-correction instead of crashing the agent loop.

[INPUT]
- agent.errors.fault_side::FaultSide, classify_tool_fault_side (POS: Deterministic fault-side attribution.  Pure functions — no I/O, no side effects.)
- agent.resilience.error_recovery::ErrorSelfCorrectionGovernor (POS: Harness resilience engine to self-heal runtime errors and avoid catastrophic failures.)
- agent.security.guards.loop_guard.suggestions.core::get_tool_suggestion (POS: Core functions and static suggestions for loop detection.)
- agent.middlewares.terminal_errors::is_search_config_or_auth_error, register_config_or_auth_error (POS: tells a search failure only the owner of the configuration can fix; files the family category of a typed configuration, credential or launch failure for the circuit breaker)
- core.security.model_directed_notes::SELF_CORRECTION_OPEN, ENGINE_LIMIT_OPEN (POS: the openings of the notes the replan loop appends to a tool error, so a person is shown only what precedes them)
- utils.errors::ToolError, ToolErrorCategory (POS: Framework-level error handling. Defines ToolError (implementing format_for_llm protocol) and ModelOutputValidator for structured error reporting.)

[OUTPUT]
- ReplanMiddleware: Catches tool execution errors and triggers a replan loop.
- ENGINE_LIMIT_KWARG: the ``additional_kwargs`` key under which a result names the run limit it reports
- REPLAN_LIMIT_TYPE: the limit a result reports once a tool has failed more often than the loop allows
- reset_replan_attempts: opens the per-tool failure counters of a run, one dict that every call of the run updates in place
- get_replan_error_summary, get_max_consecutive_replan_errors: read-only views of those counters

[POS]
Dynamic replan loop: it answers a failed tool call before the executor reads the exception, so it counts failures per
tool in one dict per run (an unrelated success never resets a persistently failing tool's counter) and files a typed
configuration, credential or launch failure for the circuit breaker, which the executor never gets to file. The result's
``additional_kwargs`` carry only the ``ToolErrorCategory`` a ``ToolError`` declares (or ``config_or_auth`` for a search
failure only the owner of the search configuration can fix) when the step needs it to blame the right side and, once a
tool has failed too often, the limit under ``ENGINE_LIMIT_KWARG``, so the stream reads the limit from that field and
not from the error text.
"""

import logging
from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from typing import Any

from langchain.agents.middleware import AgentMiddleware
from langchain.agents.middleware.types import ToolCallRequest
from langchain_core.messages import ToolMessage
from langgraph.types import Command

from myrm_agent_harness.agent.errors.fault_side import FaultSide, classify_tool_fault_side
from myrm_agent_harness.agent.middlewares.terminal_errors import (
    is_search_config_or_auth_error,
    register_config_or_auth_error,
)
from myrm_agent_harness.core.security.model_directed_notes import ENGINE_LIMIT_OPEN, SELF_CORRECTION_OPEN
from myrm_agent_harness.utils.errors import ToolError, ToolErrorCategory

logger = logging.getLogger(__name__)

ENGINE_LIMIT_KWARG = "engine_limit"
REPLAN_LIMIT_TYPE = "max_replan_attempts"

_per_tool_errors_var: ContextVar[dict[str, int] | None] = ContextVar("replan_per_tool_errors", default=None)


def _declared_category(error: Exception) -> str | None:
    """The category *error* names: the one a ``ToolError`` declares, or ``config_or_auth`` for a search failure that
    only the owner of the search configuration can fix.

    The search tool raises that failure as it is, so it cannot declare a category of its own.
    """
    if isinstance(error, ToolError):
        return error.error_category
    return ToolErrorCategory.CONFIG_OR_AUTH.value if is_search_config_or_auth_error(error) else None


def _failure_kwargs(error: Exception) -> dict[str, str]:
    """The category of *error* the result carries when the step needs it to blame the right side.

    A step with no category is blamed on the tool itself: right for a command that failed, wrong for a call a
    guardrail blocked or a search key the provider turned away. An execution category is left out, since the default
    already blames the tool and carrying it would put a badge on every failed command. Only a ``ToolErrorCategory`` is
    carried, as its plain value: the front end names exactly those categories, and a member stringifies as
    ``ToolErrorCategory.X`` wherever it is used as a label.
    """
    try:
        value = ToolErrorCategory(_declared_category(error)).value
    except ValueError:
        return {}
    return {} if classify_tool_fault_side(value) is FaultSide.HARNESS_TOOL else {"error_category": value}


def reset_replan_attempts() -> None:
    """Open the per-tool failure counters of a run: one dict, bound in the context the run executes in.

    A tool call and a model call run in copies of that context, and a value bound in a copy ends with it, so the
    next call would read the old one. Every reader and writer therefore updates this one dict in place.
    """
    _per_tool_errors_var.set({})


def _run_counters() -> dict[str, int]:
    """The counters of the run in this context; bound here when no run has opened them."""
    counters = _per_tool_errors_var.get()
    if counters is None:
        counters = {}
        _per_tool_errors_var.set(counters)
    return counters


def get_replan_error_summary() -> dict[str, int]:
    """Return a read-only copy of current per-tool replan error counters."""
    counters = _per_tool_errors_var.get()
    return dict(counters) if counters else {}


def get_max_consecutive_replan_errors() -> int:
    """Return the maximum consecutive error count across all tools in the current context."""
    summary = get_replan_error_summary()
    return max(summary.values()) if summary else 0


class ReplanMiddleware(AgentMiddleware[Any, Any]):
    """Catches tool execution errors and triggers a replan loop.

    Error counting is per-tool: only that tool's own success resets its counter.
    This prevents patterns like ``skill_select(OK) → bash(FAIL) → skill_select(OK)``
    from resetting bash's failure count.
    """

    @property
    def name(self) -> str:
        return "replan_middleware"

    def __init__(self, max_attempts: int = 3):
        self.max_attempts = max_attempts

    def _handle_tool_success(self, tool_name: str) -> None:
        counters = _per_tool_errors_var.get()
        if counters:
            counters.pop(tool_name, None)

    def _build_replan_error_message(
        self,
        request: ToolCallRequest,
        *,
        tool_name: str,
        error: Exception,
        attempts: int,
    ) -> ToolMessage:
        if attempts > self.max_attempts:
            logger.warning(
                "ReplanNode limit exceeded for '%s' (%d attempts)",
                tool_name,
                attempts,
            )
            error_content = (
                f"ToolExecutionError: {error}\n\n"
                f"{ENGINE_LIMIT_OPEN}{REPLAN_LIMIT_TYPE} exceeded ({self.max_attempts}). "
                "Stop trying to use this tool."
            )
            return ToolMessage(
                content=error_content,
                name=tool_name,
                tool_call_id=request.tool_call["id"],
                status="error",
                additional_kwargs={**_failure_kwargs(error), ENGINE_LIMIT_KWARG: REPLAN_LIMIT_TYPE},
            )

        tool_args = request.tool_call.get("args", {})
        target = str(tool_args.get("path", tool_args.get("url", tool_args.get("command", ""))))[:200]
        logger.warning("ReplanNode caught tool error in '%s': %s", tool_name, error)

        from myrm_agent_harness.agent.resilience.error_recovery import (
            ErrorSelfCorrectionGovernor,
        )
        from myrm_agent_harness.agent.security.guards.loop_guard.suggestions.core import (
            get_tool_suggestion,
        )

        suggestion = get_tool_suggestion(tool_name)
        governor = ErrorSelfCorrectionGovernor(max_recovery_attempts=self.max_attempts)
        outcome = governor.diagnose_and_suggest_repair(
            operation=tool_name,
            target=target or "unknown",
            error_message=str(error),
            attempt=attempts,
        )

        # The error text goes in once, first: the model holds the call it made, so only the diagnosis and the
        # tool's hint add information. The result is re-sent with every later request, so repeats cost every round.
        error_content = (
            f"ToolExecutionError: {error}\n\n"
            f"{SELF_CORRECTION_OPEN}\n"
            f"{outcome.diagnostic_details}\n\n"
            f"Diagnostic Hint: {suggestion}"
        )
        return ToolMessage(
            content=error_content,
            name=tool_name,
            tool_call_id=request.tool_call["id"],
            status="error",
            additional_kwargs=_failure_kwargs(error),
        )

    def _handle_tool_error(
        self,
        request: ToolCallRequest,
        *,
        tool_name: str,
        error: Exception,
    ) -> ToolMessage:
        from langgraph.errors import GraphInterrupt

        if isinstance(error, (GraphInterrupt, InterruptedError)):
            raise error

        register_config_or_auth_error(error, tool_name)
        counters = _run_counters()
        attempts = counters.get(tool_name, 0) + 1
        counters[tool_name] = attempts
        return self._build_replan_error_message(
            request,
            tool_name=tool_name,
            error=error,
            attempts=attempts,
        )

    async def awrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], Awaitable[ToolMessage | Command[Any]]],
    ) -> ToolMessage | Command[Any]:
        tool_name = request.tool_call.get("name", "unknown")
        try:
            result = await handler(request)
            self._handle_tool_success(tool_name)
            return result
        except Exception as exc:
            return self._handle_tool_error(request, tool_name=tool_name, error=exc)


__all__ = [
    "ENGINE_LIMIT_KWARG",
    "REPLAN_LIMIT_TYPE",
    "ReplanMiddleware",
    "get_max_consecutive_replan_errors",
    "get_replan_error_summary",
    "reset_replan_attempts",
]
