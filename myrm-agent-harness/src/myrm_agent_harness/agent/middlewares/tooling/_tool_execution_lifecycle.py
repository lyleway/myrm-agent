"""Tool execution lifecycle helpers for the interception middleware.

Handles dynamic tool resolution, heartbeat emission during long-running
executions, and structured error / cancellation handling.

[INPUT]
- langchain.agents.middleware::ToolCallRequest
- agent.errors.tool_error_category::ToolErrorCategory (POS: Canonical tool error categories for structured error classification.)
- agent.middlewares._session_context (POS: active tool registry)
- agent.middlewares.terminal_errors::register_terminal_error (POS: files the terminal category of a tool exception for the circuit breaker)
- agent.middlewares.tooling._tool_helpers (POS: error formatting)
- core.security.model_directed_notes::SYSTEM_NOTE_OPEN (POS: the opening every model-directed note shares, so a person is shown only what precedes it)
- utils.runtime.cancellation::reraise_if_cancelled (POS: keep a stop aimed at this task from being absorbed as an SDK cancel-scope leak)

[OUTPUT]
- resolve_dynamic_tool: Resolve ToolNode misses via the active agent ToolRegistry
- emit_tool_heartbeat: Periodic heartbeat for long-running tools
- handle_cancellation: Structured cancellation handling for a tool task that was cancelled
- report_tool_cancelled: hook + stream event + the cancelled result, shared by a cancelled task and a cut-off call
- handle_execution_error: Structured error handling with ToolStuckException support + terminal error registration

[POS]
Tool execution lifecycle management — invocation dispatch, result capture,
error handling, and telemetry emission for the tool interceptor middleware.
"""

from __future__ import annotations

import asyncio
import time
from typing import TYPE_CHECKING

from langchain.agents.middleware import ToolCallRequest
from langchain_core.messages import ToolMessage

from myrm_agent_harness.agent.errors.tool_error_category import ToolErrorCategory
from myrm_agent_harness.agent.middlewares.terminal_errors import register_terminal_error
from myrm_agent_harness.agent.middlewares.tooling._tool_helpers import (
    format_tool_error,
    make_error_msg,
)
from myrm_agent_harness.core.security.model_directed_notes import SYSTEM_NOTE_OPEN
from myrm_agent_harness.utils.logger_utils import get_agent_logger
from myrm_agent_harness.utils.runtime.cancellation import reraise_if_cancelled

if TYPE_CHECKING:
    from langchain_core.tools import BaseTool

logger = get_agent_logger(__name__)


# ---------------------------------------------------------------------------
# Dynamic tool resolution
# ---------------------------------------------------------------------------


def resolve_dynamic_tool(request: ToolCallRequest) -> ToolCallRequest:
    """Resolve ToolNode misses via the active agent ToolRegistry."""
    if request.tool is not None:
        return request

    from myrm_agent_harness.agent.middlewares._session_context import (
        get_active_resolved_tools,
        get_active_tool_registry,
    )

    call_name = str(request.tool_call.get("name", ""))
    registry = get_active_tool_registry()
    candidate_names = {call_name}
    if not call_name.endswith("_tool"):
        candidate_names.add(f"{call_name}_tool")
    else:
        candidate_names.add(call_name.removesuffix("_tool"))

    search_pool: list[BaseTool] = []
    resolved_tools = get_active_resolved_tools()
    if resolved_tools:
        search_pool.extend(resolved_tools)
    if registry is not None:
        search_pool.extend(registry.resolve())
        search_pool.extend(registry.get_runtime_tools())

    seen: set[str] = set()
    for resolved_tool in search_pool:
        if resolved_tool.name in seen:
            continue
        seen.add(resolved_tool.name)
        if resolved_tool.name in candidate_names:
            logger.warning(
                "Dynamic tool resolve: matched '%s' -> '%s'",
                call_name,
                resolved_tool.name,
            )
            return request.override(tool=resolved_tool)

    if registry is None:
        logger.warning("Dynamic tool resolve: no active ToolRegistry for '%s'", call_name)
    else:
        logger.warning(
            "Dynamic tool resolve: no match for '%s' among %d tools: %s",
            call_name,
            len(seen),
            sorted(seen),
        )
    return request


# ---------------------------------------------------------------------------
# Heartbeat
# ---------------------------------------------------------------------------


async def emit_tool_heartbeat(tool_name: str, tool_call_id: str, start_time: float) -> None:
    """Emit periodic heartbeat events for long-running tools."""
    from myrm_agent_harness.agent.streaming.types import AgentEventType
    from myrm_agent_harness.utils.runtime.progress_sink import get_tool_progress_sink

    await asyncio.sleep(3.0)

    while True:
        try:
            sink = get_tool_progress_sink()
            if sink:
                elapsed_ms = int((time.time() - start_time) * 1000)
                await sink.emit(
                    {
                        "type": AgentEventType.TOOL_HEARTBEAT.value,
                        "step_key": f"{tool_name}_heartbeat",
                        "tool_name": tool_name,
                        "tool_call_id": tool_call_id,
                        "elapsed_ms": elapsed_ms,
                    }
                )
        except Exception as e:
            logger.debug("Failed to emit tool heartbeat: %s", e)

        await asyncio.sleep(3.0)


# ---------------------------------------------------------------------------
# Cancellation handling
# ---------------------------------------------------------------------------


async def handle_cancellation(
    e: asyncio.CancelledError,
    tool_name: str,
    tool_call_id: str,
    tool_args: dict[str, object],
    start_time: float,
) -> ToolMessage:
    """Handle a cancelled tool task: report it unless the stop was aimed at this very task, which is re-raised."""
    reraise_if_cancelled(e)

    error_msg = str(e) if e.args else ""
    if "timeout" in error_msg.lower():
        cancel_reason = "timeout"
    elif "user" in error_msg.lower():
        cancel_reason = "user_cancelled"
    elif "session" in error_msg.lower():
        cancel_reason = "session_ended"
    else:
        cancel_reason = "user_cancelled"

    return await report_tool_cancelled(tool_name, tool_call_id, tool_args, start_time, cancel_reason)


async def report_tool_cancelled(
    tool_name: str,
    tool_call_id: str,
    tool_args: dict[str, object],
    start_time: float,
    cancel_reason: str,
) -> ToolMessage:
    """Announce a cancelled tool call (hook, stream event) and build the result the model sees.

    The first line is what a person is shown. The note after it is for the model: a call cut off mid-flight may have
    done part or all of its work, so the model must look at the current state before repeating it.
    """
    from myrm_agent_harness.agent.hooks.executor import fire_hook
    from myrm_agent_harness.agent.hooks.types import HookEvent
    from myrm_agent_harness.agent.streaming.types import AgentEventType

    logger.warning("Tool cancelled [%s]: %s", tool_name, cancel_reason)

    await fire_hook(
        HookEvent.POST_TOOL_USE_CANCELLED,
        {
            "tool_name": tool_name,
            "tool_input": tool_args,
            "tool_call_id": tool_call_id,
            "cancel_reason": cancel_reason,
        },
    )

    try:
        from myrm_agent_harness.utils.runtime.progress_sink import (
            get_tool_progress_sink,
        )

        sink = get_tool_progress_sink()
        if sink:
            duration_ms = int((time.time() - start_time) * 1000)
            await sink.emit(
                {
                    "type": AgentEventType.TOOL_CANCELLED.value,
                    "data": {
                        "tool_name": tool_name,
                        "cancel_reason": cancel_reason,
                        "duration_ms": duration_ms,
                    },
                }
            )
    except Exception as exc:
        logger.warning("Failed to emit TOOL_CANCELLED event: %s", exc)

    return make_error_msg(
        tool_name,
        tool_call_id,
        f"{tool_name} was cancelled ({cancel_reason})\n\n{SYSTEM_NOTE_OPEN}The call was cut off before it finished, so "
        "whether it took effect is unknown. Check the current state before repeating it.]",
        error_category=ToolErrorCategory.TOOL_CANCELLED,
    )


# ---------------------------------------------------------------------------
# Execution error handling
# ---------------------------------------------------------------------------


async def handle_execution_error(
    e: Exception, tool_name: str, tool_call_id: str, tool_args: dict[str, object]
) -> ToolMessage:
    """Handle unexpected execution errors with hooks."""
    from langgraph.errors import GraphInterrupt

    if isinstance(e, (GraphInterrupt, InterruptedError)):
        raise e

    from myrm_agent_harness.agent.errors.agent_errors import ToolStuckException

    if isinstance(e, ToolStuckException):
        from langgraph.types import interrupt

        logger.warning(
            "ToolStuckException → GraphInterrupt [%s]: %s",
            tool_name,
            str(e)[:200],
        )
        interrupt(e.interrupt_payload(tool_name, tool_call_id))

    error_type = type(e).__name__
    error_msg = str(e)
    logger.warning(
        "Tool execution error [%s]: %s: %s",
        tool_name,
        error_type,
        error_msg[:200],
        exc_info=e,
    )

    from myrm_agent_harness.utils.errors import ToolError

    error_category: str | None = None
    if isinstance(e, ToolError):
        error_category = e.error_category
    else:
        diagnostic_info = getattr(e, "diagnostic_info", None)
        if isinstance(diagnostic_info, dict):
            raw_category = diagnostic_info.get("error_category")
            error_category = raw_category if isinstance(raw_category, str) and raw_category else None

    register_terminal_error(e, tool_name)

    from myrm_agent_harness.agent.hooks.executor import fire_hook
    from myrm_agent_harness.agent.hooks.types import HookEvent

    await fire_hook(
        HookEvent.POST_TOOL_USE_FAILURE,
        {
            "tool_name": tool_name,
            "tool_input": tool_args,
            "error": f"{error_type}: {error_msg}",
            "tool_call_id": tool_call_id,
            "error_category": error_category,
        },
    )

    from myrm_agent_harness.agent.middlewares.tooling._mutation_verifier import (
        record_mutation_result,
    )

    record_mutation_result(
        tool_name=tool_name,
        tool_args=dict(tool_args),
        is_error=True,
        error_content=f"{error_type}: {error_msg}"[:200],
    )

    return make_error_msg(
        tool_name,
        tool_call_id,
        format_tool_error(e, tool_name),
        error_category=error_category,
    )
