"""Delegate tasks to external ACP-compatible agents.

Allows any LangChain agent to hand off work to Claude Code, Codex CLI,
Gemini CLI, or any other agent that implements the ACP protocol or a CLI
interface via the unified RuntimePool.

[INPUT]
- myrm_agent_harness.core.events.types::AgentEventType (POS: streaming event types and enums, framework-agnostic)
- myrm_agent_harness.toolkits.acp.delegate_report::DelegatedTurnError, failure_receipt (POS: What a delegated turn reports)
- myrm_agent_harness.toolkits.acp.delegate_turn::run_turn_and_collect (POS: The runner of one delegated turn: its reply, its metadata and the notices it reports)
- myrm_agent_harness.toolkits.acp.types::AcpErrorCode, normalize_roots, normalize_workspace (POS: ACP runtime type definitions layer. Provides all ACP-related core abstractions and data structures, serving as the foundation for the entire ACP module)
- myrm_agent_harness.toolkits.acp.types::DelegationPool, PermissionBroker (POS: ACP runtime type definitions layer. Provides all ACP-related core abstractions and data structures, serving as the foundation for the entire ACP module) [TYPE_CHECKING]
- myrm_agent_harness.utils.runtime.progress_sink::get_tool_progress_sink (POS: Progress event push mechanism. Tools implicitly obtain a sink via ContextVar to push intermediate progress events to the Agent SSE stream)

[OUTPUT]
- create_invoke_acp_agent_tool: Create the invoke_acp_agent tool.

[POS]
Delegate tasks to external ACP-compatible agents.
"""

from __future__ import annotations

import logging
import time
from typing import TYPE_CHECKING, Literal

from langchain.tools import tool
from pydantic import BaseModel, Field

from myrm_agent_harness.core.events.types import AgentEventType
from myrm_agent_harness.toolkits.acp.delegate_report import DelegatedTurnError, failure_receipt
from myrm_agent_harness.toolkits.acp.delegate_turn import run_turn_and_collect
from myrm_agent_harness.toolkits.acp.types import (
    AcpErrorCode,
    normalize_roots,
    normalize_workspace,
)
from myrm_agent_harness.utils.runtime.progress_sink import get_tool_progress_sink

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from langchain_core.tools import BaseTool

    from myrm_agent_harness.toolkits.acp.types import DelegationPool, PermissionBroker


logger = logging.getLogger(__name__)

MAX_TASK_BYTES = 2 * 1024 * 1024  # 2 MB
# How often a task is run again after its agent crashed before it started a tool; no other failure is run again.
_MAX_RETRIES = 1
# A rate limit and a timeout are conditions of the agent's service that the operator cannot fix: they are logged as
# warnings and every other failure as an error.
_EXPECTED_FAILURES = frozenset({AcpErrorCode.RATE_LIMITED, AcpErrorCode.TIMEOUT})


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
        attempt = 0
        while True:
            attempt += 1
            try:
                result, meta = await run_turn_and_collect(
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
            except DelegatedTurnError as failure:
                if failure.crashed_before_any_tool_call and attempt <= _MAX_RETRIES:
                    logger.warning("acp_invoke_retry agent=%s attempt=%d error=%s", agent_name, attempt, failure)
                    continue

                elapsed = time.monotonic() - t0
                logger.log(
                    logging.WARNING if failure.code in _EXPECTED_FAILURES else logging.ERROR,
                    "acp_invoke_error agent=%s category=%s retryable=%s elapsed=%.1fs tools=%d attempts=%d error=%s",
                    agent_name,
                    failure.code,
                    failure.retryable,
                    elapsed,
                    failure.tool_calls,
                    attempt,
                    failure,
                )
                return failure_receipt(agent_name, failure, elapsed)
            except Exception as exc:
                logger.error("acp_invoke_error agent=%s error=%s", agent_name, exc, exc_info=True)
                return f"[error] Delegation to '{agent_name}' failed: {type(exc).__name__}: {exc}"

    return invoke_acp_agent_func
