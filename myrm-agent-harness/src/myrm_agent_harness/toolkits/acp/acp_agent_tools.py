"""Delegate tasks to external ACP-compatible agents.

Allows any LangChain agent to hand off work to Claude Code, Codex CLI,
Gemini CLI, or any other agent that implements the ACP protocol or a CLI
interface via the unified RuntimePool.

[INPUT]
- myrm_agent_harness.core.events.types::AgentEventType (POS: streaming event types and enums, framework-agnostic)
- myrm_agent_harness.toolkits.acp.delegate_report::STOP_NOTES, DelegateMeta, DelegateUsage, as_int, notice_step (POS: What a delegated turn reports)
- myrm_agent_harness.toolkits.acp.runtime._base::truncate_response (POS: Base class for RuntimeBackend implementations.)
- myrm_agent_harness.toolkits.acp.runtime.cli.claude::is_claude (POS: Launch knowledge of CliRuntime about the one CLI it knows)
- myrm_agent_harness.toolkits.acp.types::MCP_NOT_ATTACHED_STATUS, ROOTS_NOT_ATTACHED_STATUS, AcpErrorCode, ContinuityStatus, RuntimeEventType, StopReason, delegation_session_id, normalize_roots, normalize_workspace (POS: ACP runtime type definitions layer. Provides all ACP-related core abstractions and data structures, serving as the foundation for the entire ACP module)
- myrm_agent_harness.toolkits.acp.types::DelegationPool, PermissionBroker (POS: ACP runtime type definitions layer. Provides all ACP-related core abstractions and data structures, serving as the foundation for the entire ACP module) [TYPE_CHECKING]
- myrm_agent_harness.utils.runtime.cancellation::get_cancel_token (POS: Cancellation token mechanism. Provides request-level cancellation state management with graceful async cancellation support)
- myrm_agent_harness.utils.runtime.cancel_hook::on_token_cancelled (POS: Cancellation bridge for streams that must be stopped from outside)
- myrm_agent_harness.utils.runtime.progress_sink::ToolProgressSink, get_tool_progress_sink (POS: Progress event push mechanism. Tools implicitly obtain a sink via ContextVar to push intermediate progress events to the Agent SSE stream)

[OUTPUT]
- create_invoke_acp_agent_tool: Create the invoke_acp_agent tool.

[POS]
Delegate tasks to external ACP-compatible agents.
"""

from __future__ import annotations

import logging
import time
from contextlib import aclosing
from typing import TYPE_CHECKING, Literal
from uuid import uuid4

from langchain.tools import tool
from pydantic import BaseModel, Field

from myrm_agent_harness.core.events.types import AgentEventType
from myrm_agent_harness.toolkits.acp.delegate_report import (
    STOP_NOTES,
    DelegateMeta,
    DelegateUsage,
    as_int,
    notice_step,
)
from myrm_agent_harness.toolkits.acp.runtime._base import truncate_response
from myrm_agent_harness.toolkits.acp.runtime.cli.claude import is_claude
from myrm_agent_harness.toolkits.acp.types import (
    MCP_NOT_ATTACHED_STATUS,
    ROOTS_NOT_ATTACHED_STATUS,
    AcpErrorCode,
    ContinuityStatus,
    RuntimeEventType,
    StopReason,
    delegation_session_id,
    normalize_roots,
    normalize_workspace,
)
from myrm_agent_harness.utils.runtime.cancel_hook import on_token_cancelled
from myrm_agent_harness.utils.runtime.cancellation import get_cancel_token
from myrm_agent_harness.utils.runtime.progress_sink import ToolProgressSink, get_tool_progress_sink

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from langchain_core.tools import BaseTool

    from myrm_agent_harness.toolkits.acp.types import DelegationPool, PermissionBroker


logger = logging.getLogger(__name__)

MAX_TASK_BYTES = 2 * 1024 * 1024  # 2 MB
_MAX_RETRIES = 1
_DEFAULT_MAX_TURNS = 25


def create_invoke_acp_agent_tool(
    pool: DelegationPool,
    *,
    workspace: str,
    roots: Callable[[], Sequence[str]] | None = None,
    session_scope: str | None = None,
    permissions: PermissionBroker | None = None,
) -> BaseTool:
    """Create the invoke_acp_agent tool.

    Args:
        pool: Pre-configured pool (a ``RuntimePool`` or any ``DelegationPool``) with registered backends.
        workspace: Absolute directory every delegated turn starts in; the host names it, the tool never infers it.
        roots: Called at the start of every call for the absolute folders beside ``workspace`` the turn may work in
            too (``run_turn``'s ``roots``). The host's grants change while a conversation goes on, so the set is
            asked for at each call and never remembered; a relative folder fails that call with the error text.
        session_scope: Optional chat/session id for stable CLI resume keys.
        permissions: Who is asked, mid-turn, before a ``safe`` agent edits or runs something; without one such an
            agent may only read.

    Returns:
        A LangChain tool function.

    Raises:
        ValueError: If ``workspace`` is not an absolute path.
    """
    workspace = normalize_workspace(workspace)

    tool_description = """Invoke an external ACP coding agent.

Use this tool when you need another AI agent (Claude Code, Codex, Gemini CLI, etc.)
to perform a coding task. The external agent runs as a separate process with its own
context and capabilities.

## Parameters
- agent_name: Name of the external agent backend (e.g. 'claude', 'codex', 'gemini').
- task: Clear, complete description of what the agent should do.
  Include all necessary context (file paths, goals, requirements) — the external agent has NO access to your conversation.
- mode: 'persistent' (default) reuses the session for follow-up turns;
  'oneshot' creates a fresh session each time.

## When to use
- Complex coding tasks that benefit from a specialized external agent's capabilities
- Tasks requiring different tool sets or model capabilities
- Offloading heavy, multi-file code modifications or repo-level workflows

## When NOT to use
- Simple file reads, edits, searches, or terminal commands (use local built-in tools instead)
- Internal multi-agent subtasks (use delegate_task_tool instead)

## Notes
- The external agent runs independently — provide ALL context in the task.
- Response is the agent's complete text output (tool calls are summarized).
- If agent_name is unknown or not a configured backend, the error lists currently configured backends.
"""

    class InvokeACPAgentInput(BaseModel):
        agent_name: str = Field(description="Name of the external agent")
        task: str = Field(description="Complete task description with full context")
        mode: Literal["persistent", "oneshot"] = Field(
            default="persistent",
            description="'persistent' (default) to reuse session across turns, or 'oneshot' for a fresh session",
        )

    @tool("invoke_acp_agent_tool", description=tool_description, args_schema=InvokeACPAgentInput)
    async def invoke_acp_agent_func(
        agent_name: str,
        task: str,
        mode: Literal["persistent", "oneshot"] = "persistent",
    ) -> str:
        """Invoke an external ACP agent and return its response."""
        if mode not in ("persistent", "oneshot"):
            return f"[error] Invalid mode '{mode}'. Use 'persistent' or 'oneshot'."

        task_size = len(task.encode("utf-8"))
        if task_size > MAX_TASK_BYTES:
            return f"[error] Task too large ({task_size} bytes). Max: {MAX_TASK_BYTES} bytes."

        logger.info("acp_invoke agent=%s mode=%s task_length=%d", agent_name, mode, len(task))

        t0 = time.monotonic()
        for attempt in range(_MAX_RETRIES + 1):
            try:
                result, meta = await _run_turn_and_collect(
                    pool,
                    agent_name,
                    task,
                    workspace=workspace,
                    roots=normalize_roots(workspace, roots() if roots is not None else ()),
                    mode=mode,
                    session_scope=session_scope,
                    permissions=permissions,
                )
                elapsed = time.monotonic() - t0
                truncated = result.endswith("[truncated — response exceeded limit]")
                usage = meta.get("usage")

                log_parts = [
                    f"agent={agent_name}",
                    f"elapsed={elapsed:.1f}s",
                    f"chars={len(result)}",
                    f"tools={meta['tool_calls']}",
                    f"errors={meta['errors']}",
                    f"truncated={truncated}",
                ]
                if usage:
                    log_parts.append(f"tokens={usage['total_tokens']}")
                logger.info("acp_invoke_done %s", " ".join(log_parts))

                summary = f"agent={agent_name}, elapsed={elapsed:.1f}s, truncated={truncated}"
                if meta["tool_calls"]:
                    summary += f", tool_calls={meta['tool_calls']}"
                if usage:
                    summary += f", tokens={usage['total_tokens']}"
                    sink = get_tool_progress_sink()
                    if sink:
                        cfg = pool.get_config(agent_name)
                        auth_mode = cfg.auth_mode if cfg else "subscription"
                        await sink.emit(
                            {
                                "type": AgentEventType.TOKEN_USAGE.value,
                                "data": {
                                    "source": f"invoke_acp:{agent_name}",
                                    "input_tokens": usage["input_tokens"],
                                    "output_tokens": usage["output_tokens"],
                                    "total_tokens": usage["total_tokens"],
                                    # Subscription delegations run on the user's own plan, so they
                                    # carry no metered API cost in our ledger; api_key mode is billable.
                                    "auth_mode": auth_mode,
                                    "billable": auth_mode == "api_key",
                                },
                            }
                        )

                return f"{result}\n\n[Delegation: {summary}]"
            except KeyError as exc:
                available = ", ".join(pool.available_backends) or "(none configured)"
                return f"[error] {exc}. Available backends: {available}"
            except Exception as exc:
                elapsed = time.monotonic() - t0
                retryable = getattr(getattr(exc, "__cause__", None), "retryable", False) or getattr(
                    exc, "retryable", False
                )
                last_error = f"{type(exc).__name__}: {exc}"
                if retryable and attempt < _MAX_RETRIES:
                    logger.warning(
                        "acp_invoke_retry agent=%s attempt=%d error=%s",
                        agent_name,
                        attempt + 1,
                        exc,
                    )
                    continue

                logger.error("acp_invoke_error agent=%s error=%s", agent_name, exc, exc_info=True)
                return f"[error] Delegation to '{agent_name}' failed: {last_error}"

        logger.error("acp_invoke_retry_exhausted agent=%s retries=%d", agent_name, _MAX_RETRIES)
        return f"[error] Delegation to '{agent_name}' failed after {_MAX_RETRIES + 1} attempts: {last_error}"

    return invoke_acp_agent_func


async def _run_turn_and_collect(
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
                        exc = RuntimeError(message)
                        # A turn that timed out used its whole budget: running it again would use the budget a second
                        # time and hand the agent the same task twice.
                        retryable = getattr(error_data, "retryable", False) and code is not AcpErrorCode.TIMEOUT
                        exc.retryable = retryable  # type: ignore[attr-defined]
                        raise exc
            elif event.type == RuntimeEventType.DONE:
                stop = StopReason.of(event.data.get("stop_reason"))
                if stop is not None and stop.notice is not None:
                    logger.info("acp_delegate_stopped_early agent=%s reason=%s", agent_name, stop)
                    stopped_early = stop
                    if sink:
                        await sink.emit(notice_step(agent_name, stop.notice))
            elif event.type == RuntimeEventType.STATUS_UPDATE:
                status = event.data.get("status", "")
                message = event.data.get("message", "")
                if status == "warning":
                    error_count += 1
                logger.info("acp_delegate_status agent=%s status=%s msg=%s", agent_name, status, message)
                if sink:
                    continuity = ContinuityStatus.of(status)
                    if continuity is not None:
                        await sink.emit(notice_step(agent_name, continuity))
                    elif status in (MCP_NOT_ATTACHED_STATUS, ROOTS_NOT_ATTACHED_STATUS):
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
