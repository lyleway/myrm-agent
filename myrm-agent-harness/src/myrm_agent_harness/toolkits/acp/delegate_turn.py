"""One delegated turn, run to its end: the reply text an external agent gives, the metadata of the turn, and the
notices the person is shown for what the turn lacked.

[INPUT]
- myrm_agent_harness.core.events.types::AgentEventType (POS: streaming event types and enums, framework-agnostic)
- myrm_agent_harness.toolkits.acp.context_brief::HISTORY_RELAYED_STATUS (POS: The earlier conversation a fresh agent session is given back)
- myrm_agent_harness.toolkits.acp.delegate_report::STOP_NOTES, DelegateMeta, DelegateUsage, as_int, notice_step (POS: What a delegated turn reports)
- myrm_agent_harness.toolkits.acp.mcp_servers::MEMORY_SERVER_NAME (POS: The MCP servers a host hands a delegated agent)
- myrm_agent_harness.toolkits.acp.runtime._base::truncate_response (POS: Base class for RuntimeBackend implementations.)
- myrm_agent_harness.toolkits.acp.runtime.cli.claude::is_claude (POS: Launch knowledge of CliRuntime about the one CLI it knows)
- myrm_agent_harness.toolkits.acp.status_updates::IMAGES_NOT_SENT_STATUS, MCP_NOT_ATTACHED_STATUS, ROOTS_NOT_ATTACHED_STATUS, UNAPPROVED_WRITE_STATUS, ContinuityStatus, StopReason (POS: ACP status_update vocabulary: the notices a turn reports to its host, and the factories that build them)
- myrm_agent_harness.toolkits.acp.types::AcpErrorCode, RuntimeEventType, delegation_session_id (POS: ACP runtime type definitions layer. Provides all ACP-related core abstractions and data structures, serving as the foundation for the entire ACP module)
- myrm_agent_harness.toolkits.acp.types::DelegationPool, PermissionBroker (POS: ACP runtime type definitions layer. Provides all ACP-related core abstractions and data structures, serving as the foundation for the entire ACP module) [TYPE_CHECKING]
- myrm_agent_harness.utils.runtime.cancel_hook::on_token_cancelled (POS: Cancellation bridge for streams that must be stopped from outside)
- myrm_agent_harness.utils.runtime.cancellation::get_cancel_token (POS: Cancellation token mechanism. Provides request-level cancellation state management with graceful async cancellation support)
- myrm_agent_harness.utils.runtime.progress_sink::ToolProgressSink, get_tool_progress_sink (POS: Progress event push mechanism. Tools implicitly obtain a sink via ContextVar to push intermediate progress events to the Agent SSE stream)

[OUTPUT]
- run_turn_and_collect: runs one delegated turn to its end and returns the reply text and the metadata of the turn
- DelegatedTurnError: the error that ends a delegated turn which failed; ``retryable`` says whether the same task may run again

[POS]
The runner of one delegated turn: the event stream of the turn becomes the reply, the tool-call count, the token usage and
the notices the tool reports to the person. ``invoke_acp_agent_tool`` (``acp_agent_tools.py``) calls it once per attempt.
"""

from __future__ import annotations

import logging
from contextlib import aclosing
from typing import TYPE_CHECKING
from uuid import uuid4

from myrm_agent_harness.core.events.types import AgentEventType
from myrm_agent_harness.toolkits.acp.context_brief import HISTORY_RELAYED_STATUS
from myrm_agent_harness.toolkits.acp.delegate_report import (
    STOP_NOTES,
    DelegateMeta,
    DelegateUsage,
    as_int,
    notice_step,
)
from myrm_agent_harness.toolkits.acp.mcp_servers import MEMORY_SERVER_NAME
from myrm_agent_harness.toolkits.acp.runtime._base import truncate_response
from myrm_agent_harness.toolkits.acp.runtime.cli.claude import is_claude
from myrm_agent_harness.toolkits.acp.status_updates import (
    IMAGES_NOT_SENT_STATUS,
    MCP_NOT_ATTACHED_STATUS,
    ROOTS_NOT_ATTACHED_STATUS,
    UNAPPROVED_WRITE_STATUS,
    ContinuityStatus,
    StopReason,
)
from myrm_agent_harness.toolkits.acp.types import AcpErrorCode, RuntimeEventType, delegation_session_id
from myrm_agent_harness.utils.runtime.cancel_hook import on_token_cancelled
from myrm_agent_harness.utils.runtime.cancellation import get_cancel_token
from myrm_agent_harness.utils.runtime.progress_sink import ToolProgressSink, get_tool_progress_sink

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from myrm_agent_harness.toolkits.acp.types import DelegationPool, PermissionBroker

logger = logging.getLogger(__name__)

_DEFAULT_MAX_TURNS = 25

# The statuses a turn reports as a notice the UI words itself, each with the state it is shown in. A write the host
# never approved has already happened, so it is a warning; the others say what the turn lacked, and the turn goes on.
_HOST_NOTICE_STATES: dict[str, str] = {
    IMAGES_NOT_SENT_STATUS: "completed",
    HISTORY_RELAYED_STATUS: "completed",
    ROOTS_NOT_ATTACHED_STATUS: "completed",
    UNAPPROVED_WRITE_STATUS: "warning",
}


def _withholds_memory(data: Mapping[str, object]) -> bool:
    """Whether an ``mcp_not_attached`` status names the memory server, which its notice is worded about."""
    servers = data.get("servers")
    return isinstance(servers, list) and MEMORY_SERVER_NAME in servers


class DelegatedTurnError(RuntimeError):
    """The error event that ended a delegated turn; ``retryable`` says whether starting the same task again can help."""

    def __init__(self, message: str, *, retryable: bool) -> None:
        super().__init__(message)
        self.retryable = retryable


async def run_turn_and_collect(
    pool: DelegationPool,
    agent_name: str,
    task: str,
    *,
    workspace: str,
    roots: Sequence[str] = (),
    mode: str,
    session_scope: str | None = None,
    permissions: PermissionBroker | None = None,
) -> tuple[str, DelegateMeta]:
    """Stream events from pool.run_turn(), collect text, and track metadata.

    When a ToolProgressSink is available (via ContextVar, set by BaseAgent.run),
    intermediate events (tool starts, status updates) are pushed directly into
    the Agent's SSE stream, giving the frontend real-time delegation progress.

    Supports cancellation propagation: if the parent Agent's CancellationToken
    fires, the external agent process is terminated via pool.cancel().
    """
    session_id = (
        f"{agent_name}-oneshot-{uuid4().hex}" if mode == "oneshot" else delegation_session_id(agent_name, session_scope)
    )

    config = pool.get_config(agent_name)
    max_turns = config.max_turns if config else _DEFAULT_MAX_TURNS
    # Claude stops itself at the configured turn limit and says so (DONE with ``max_turn_requests``). Counting its
    # tool calls here would cut it off early, since one turn can run several tool calls; every other backend is
    # counted below.
    native_limit = config is not None and config.backend_type == "cli" and is_claude(config.command)

    sink: ToolProgressSink | None = get_tool_progress_sink()
    cancel_token = get_cancel_token()
    text_parts: list[str] = []
    tool_calls = 0
    error_count = 0
    input_tokens = 0
    output_tokens = 0
    was_cancelled = False
    turns_used: int | None = None
    stopped_early: StopReason | None = None

    # The watcher stops the delegated process the moment the token trips, even while its stream is silent.
    async with (
        aclosing(
            pool.run_turn(
                agent_name,
                task,
                session_id=session_id,
                workspace=workspace,
                mode=mode,
                roots=roots,
                permissions=permissions,
            )
        ) as events,
        on_token_cancelled(cancel_token, lambda: pool.cancel(agent_name, session_id)),
    ):
        async for event in events:
            if cancel_token and cancel_token.is_cancelled:
                logger.warning("acp_delegate_cancelled agent=%s session=%s", agent_name, session_id)
                await pool.cancel(agent_name, session_id)
                was_cancelled = True
                break

            if event.type == RuntimeEventType.TEXT_DELTA:
                content = event.data.get("content")
                if isinstance(content, str):
                    text_parts.append(content)
            elif event.type == RuntimeEventType.REASONING_DELTA:
                if sink:
                    reasoning_content = event.data.get("content")
                    if isinstance(reasoning_content, str) and reasoning_content:
                        await sink.emit(
                            {
                                "type": AgentEventType.REASONING.value,
                                "data": {"content": reasoning_content, "source": f"delegate:{agent_name}"},
                            }
                        )
            elif event.type == RuntimeEventType.TOOL_START:
                tool_calls += 1
                tool_name = event.data.get("tool_name", "unknown")
                logger.info("acp_delegate_tool agent=%s tool=%s (%d/%d)", agent_name, tool_name, tool_calls, max_turns)
                if max_turns > 0 and not native_limit and tool_calls >= max_turns:
                    logger.warning(
                        "acp_delegate_max_turns agent=%s turns=%d limit=%d",
                        agent_name,
                        tool_calls,
                        max_turns,
                    )
                    await pool.cancel(agent_name, session_id)
                    turns_used = tool_calls
                    break
                if sink:
                    summary = event.data.get("summary")
                    await sink.emit(
                        {
                            "type": AgentEventType.TASKS_STEPS.value,
                            "step_key": f"delegation_{agent_name}_tool",
                            "tool_name": f"delegate:{agent_name}",
                            "data": [{"text": f"{agent_name}: {tool_name}" + (f" — {summary}" if summary else "")}],
                        }
                    )
            elif event.type == RuntimeEventType.USAGE_UPDATE:
                input_tokens += as_int(event.data.get("input_tokens"))
                output_tokens += as_int(event.data.get("output_tokens"))
            elif event.type == RuntimeEventType.ERROR:
                error_data = event.data.get("error")
                code = getattr(error_data, "code", None)
                if code is AcpErrorCode.CANCELLED:
                    was_cancelled = True
                else:
                    error_count += 1
                    if hasattr(error_data, "message"):
                        message = getattr(error_data, "message", None)
                        logger.warning("acp_delegate_event_error agent=%s msg=%s", agent_name, message)
                        # A turn that timed out used its whole budget: running it again would use the budget a second
                        # time and hand the agent the same task twice.
                        retryable = bool(getattr(error_data, "retryable", False)) and code is not AcpErrorCode.TIMEOUT
                        raise DelegatedTurnError(str(message), retryable=retryable)
            elif event.type == RuntimeEventType.DONE:
                stop = StopReason.of(event.data.get("stop_reason"))
                if stop is not None and stop.notice is not None:
                    logger.info("acp_delegate_stopped_early agent=%s reason=%s", agent_name, stop)
                    stopped_early = stop
                    if sink:
                        await sink.emit(notice_step(agent_name, stop.notice))
            elif event.type == RuntimeEventType.STATUS_UPDATE:
                status = str(event.data.get("status", ""))
                message = event.data.get("message", "")
                if status == "warning":
                    error_count += 1
                logger.info("acp_delegate_status agent=%s status=%s msg=%s", agent_name, status, message)
                if sink:
                    continuity = ContinuityStatus.of(status)
                    if continuity is not None:
                        await sink.emit(notice_step(agent_name, continuity))
                    elif (state := _HOST_NOTICE_STATES.get(status)) is not None:
                        await sink.emit(notice_step(agent_name, status, state=state))
                    elif status == MCP_NOT_ATTACHED_STATUS and _withholds_memory(event.data):
                        await sink.emit(notice_step(agent_name, status))
                    else:
                        await sink.emit(
                            {
                                "type": AgentEventType.TASKS_STEPS.value,
                                "step_key": f"delegation_{agent_name}_status",
                                "tool_name": f"delegate:{agent_name}",
                                "data": [{"text": f"{agent_name}: {status}" + (f" — {message}" if message else "")}],
                            }
                        )

    max_chars = config.max_response_chars if config else 50_000
    collected = "".join(text_parts)
    if was_cancelled:
        collected += "\n\n[cancelled — user aborted delegation]"
    elif turns_used is not None:
        collected += f"\n\n[stopped — max turns limit reached ({turns_used}/{max_turns})]"
    elif stopped_early is not None:
        collected += f"\n\n{STOP_NOTES[stopped_early]}"
    result = truncate_response(collected, max_chars)

    meta = DelegateMeta(tool_calls=tool_calls, errors=error_count)
    total_tokens = input_tokens + output_tokens
    if total_tokens > 0:
        meta["usage"] = DelegateUsage(
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            total_tokens=total_tokens,
        )
    return result, meta
