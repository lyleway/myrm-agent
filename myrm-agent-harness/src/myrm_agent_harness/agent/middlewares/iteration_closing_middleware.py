"""Proactive iteration closing middleware — turns budget exhaustion into a toolless closing answer.

Counts model rounds as replies carrying ``tool_calls`` (so calls later blocked by pre-call guards still count,
while plain-text drafts do not). Once the run has spent its round budget ``B``, the next model call runs as a
budget-external closing round: ``tool_choice`` is set to ``none``, a stateless closing notice is appended to
that request only (never written to state, leaving system prompt and tool definitions intact for Prompt Cache),
and any defiant tool calls are intercepted in-place (at most one retry, then a fixed fallback reply) so they
never execute or emit ``tool_start``.

[INPUT]
- langchain.agents.middleware::AgentMiddleware, AgentState, ModelRequest, ModelResponse, hook_config (POS: LangChain middleware contract)
- langchain_core.messages::AIMessage, BaseMessage, HumanMessage (POS: LangChain message types)
- langgraph.runtime::Runtime (POS: LangGraph runtime carrying per-run context dict)
- agent.middlewares._run_notices::run_scope (POS: mutable per-run dict fallback for standalone graphs)
- agent.middlewares._session_context::get_goal_provider (POS: active GoalProvider lookup)
- core.context_vars::scoped_value (POS: ContextVar isolation helper for nested runs)
- core.message_origin::runtime_human_message (POS: runtime-written HumanMessage factory)
- utils.runtime.cancellation::OperationCancelledError, get_cancel_token (POS: run cancellation token)
- utils.runtime.steering::get_steering_token (POS: run steering token)

[OUTPUT]
- IterationClosingState: mutable per-run counter and closing lifecycle flags
- reset_iteration_closing_state / clear_iteration_closing_state / get_iteration_closing_state / is_iteration_closing_active / isolated_iteration_closing_state: ContextVar lifecycle helpers
- IterationClosingMiddleware: proactive closing, defiant tool-call interception, and goal/steering boundary middleware

[POS]
Mounted in ``build_middlewares`` after ``SkillAttenuationMiddleware`` (and ``stringified_json_args_middleware``)
and before ``ParallelToolCallsMiddleware``, so ``tool_choice="none"`` overrides skill attenuation and prevents
``ParallelToolCallsMiddleware`` from attaching ``parallel_tool_calls`` to a toolless closing call.
"""

from __future__ import annotations

import asyncio
import dataclasses
import logging
import re
from collections.abc import Awaitable, Callable, Sequence
from contextlib import AbstractContextManager
from contextvars import ContextVar

from langchain.agents.middleware import (
    AgentMiddleware,
    AgentState,
    ModelRequest,
    ModelResponse,
    hook_config,
)
from langchain_core.messages import AIMessage, AnyMessage, BaseMessage, HumanMessage
from langgraph.runtime import Runtime

from myrm_agent_harness.agent.middlewares._run_notices import run_scope
from myrm_agent_harness.agent.middlewares._session_context import get_goal_provider
from myrm_agent_harness.core.context_vars import scoped_value
from myrm_agent_harness.core.message_origin import runtime_human_message
from myrm_agent_harness.utils.runtime.cancellation import (
    OperationCancelledError,
    get_cancel_token,
)
from myrm_agent_harness.utils.runtime.steering import get_steering_token

logger = logging.getLogger(__name__)

_SCOPE_STATE_KEY = "_iteration_closing_state"
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")

_CLOSING_NOTICE = (
    "You have reached the round budget for this turn. Do NOT call any tools. "
    "Answer directly based on the evidence already gathered: summarize what has been verified, "
    "state plainly anything that could not be found or completed, and respond in the user's language."
)
_CLOSING_RETRY_NOTICE = (
    "Tool calls are disabled because the round budget is exhausted. "
    "Your previous reply attempted a tool call, which was blocked. "
    "Respond now in plain text only, with NO tool calls, summarizing verified findings and remaining gaps."
)
_CLOSING_FALLBACK_EN = (
    "I have reached the round budget for this turn and cannot run additional tool calls. "
    "Please refer to the findings gathered above, or reply to continue from where I left off."
)
_CLOSING_FALLBACK_ZH = (
    "本轮已用满轮数预算，无法继续调用工具。请参考上述已核实的信息，或回复「继续」让我从当前进度接着处理。"
)


@dataclasses.dataclass
class IterationClosingState:
    """Mutable per-run round counter and closing flags shared across middleware hooks and StreamExecutor."""

    round_budget: int
    rounds_used: int = 0
    closing_active: bool = False
    closing_completed: bool = False
    closing_fallback_text: str | None = None
    limit_event_emitted: bool = False
    segment_round_capped: bool = False
    steering_deferred_closing: bool = False


_closing_state_var: ContextVar[IterationClosingState | None] = ContextVar(
    "iteration_closing_state",
    default=None,
)


def reset_iteration_closing_state(
    round_budget: int,
    *,
    preserve_event_emitted: bool = False,
) -> IterationClosingState:
    """Bind a fresh per-run closing state before a run or segment starts."""
    previous = _closing_state_var.get()
    emitted = bool(preserve_event_emitted and previous is not None and previous.limit_event_emitted)
    state = IterationClosingState(
        round_budget=max(1, round_budget),
        limit_event_emitted=emitted,
    )
    _closing_state_var.set(state)
    return state


def clear_iteration_closing_state() -> None:
    """Clear the bound closing state at run cleanup so stale round counts never leak across runs."""
    _closing_state_var.set(None)


def get_iteration_closing_state() -> IterationClosingState | None:
    """Return the active run's closing state, or None outside an agent run."""
    return _closing_state_var.get()


def is_iteration_closing_active() -> bool:
    """Whether a proactive closing model call is currently in flight (suppresses TOOL_START emission)."""
    state = _closing_state_var.get()
    return bool(state is not None and state.closing_active)


def isolated_iteration_closing_state() -> AbstractContextManager[None]:
    """Isolate the ContextVar for nested runs so a child run never mutates its caller's round counter."""
    return scoped_value(_closing_state_var, None)


def _latest_user_contains_cjk(messages: Sequence[BaseMessage]) -> bool:
    """Inspect the latest non-synthetic user message to choose Chinese vs English fallback copy."""
    for message in reversed(messages):
        if not isinstance(message, HumanMessage):
            continue
        if message.additional_kwargs.get("is_system_synthetic"):
            continue
        text = message.content if isinstance(message.content, str) else str(message.content or "")
        return _CJK_RE.search(text) is not None
    return False


def _closing_fallback_text(messages: Sequence[BaseMessage]) -> str:
    return _CLOSING_FALLBACK_ZH if _latest_user_contains_cjk(messages) else _CLOSING_FALLBACK_EN


def _response_has_tool_calls(response: ModelResponse[object]) -> bool:
    return any(isinstance(msg, AIMessage) and bool(msg.tool_calls) for msg in response.result)


def _replace_with_fallback(response: ModelResponse[object], fallback_text: str) -> ModelResponse[object]:
    """Replace any defiant tool-calling AIMessage with a clean text-only fallback reply."""
    sanitized: list[BaseMessage] = []
    replaced = False
    for msg in response.result:
        if isinstance(msg, AIMessage) and msg.tool_calls:
            sanitized.append(AIMessage(content=fallback_text, id=msg.id))
            replaced = True
        else:
            sanitized.append(msg)
    if not replaced:
        sanitized.append(AIMessage(content=fallback_text))
    return dataclasses.replace(response, result=sanitized)


def _resolve_session_id(runtime: Runtime | None) -> str:
    ctx = getattr(runtime, "context", None) if runtime is not None else None
    if not isinstance(ctx, dict):
        return ""
    raw = ctx.get("chat_id") or ctx.get("session_id") or ctx.get("message_id") or ""
    return str(raw)


async def _has_active_goal(runtime: Runtime | None) -> bool:
    provider = get_goal_provider()
    if provider is None:
        return False
    session_id = _resolve_session_id(runtime)
    if not session_id:
        return False
    goal = await provider.get_active_goal(session_id)
    return goal is not None


def _raise_if_cancelled() -> None:
    token = get_cancel_token()
    if token is not None and token.is_cancelled:
        raise OperationCancelledError("Cancelled before iteration closing")


def _build_closing_request(
    request: ModelRequest[None],
    *,
    append_notice: bool,
    strict_retry: bool,
) -> ModelRequest[None]:
    """Build a cache-preserving closing request without altering system prompt or tool definitions."""
    overrides: dict[str, object] = {}
    if request.tools:
        overrides["tool_choice"] = "none"
    if append_notice:
        notice_text = _CLOSING_RETRY_NOTICE if strict_retry else _CLOSING_NOTICE
        closing_messages: list[AnyMessage] = [*request.messages, runtime_human_message(notice_text)]
        overrides["messages"] = closing_messages
    if not overrides:
        return request
    return request.override(**overrides)  # type: ignore[arg-type]


class IterationClosingMiddleware(AgentMiddleware[AgentState[object], None, object]):
    """Enforces round budgets via a budget-external toolless closing round instead of graph truncation."""

    def __init__(
        self,
        *,
        round_budget: int | None = None,
        enable_in_goal: bool = True,
    ) -> None:
        super().__init__()
        self._default_round_budget = round_budget
        self._enable_in_goal = enable_in_goal
        self._standalone_state: IterationClosingState | None = None

    def _resolve_state(self, runtime: Runtime | None) -> IterationClosingState | None:
        bound = _closing_state_var.get()
        if bound is not None:
            return bound
        if self._default_round_budget is None:
            return None
        ctx = getattr(runtime, "context", None) if runtime is not None else None
        if isinstance(ctx, dict):
            existing = ctx.get(_SCOPE_STATE_KEY)
            if isinstance(existing, IterationClosingState):
                return existing
            fresh = IterationClosingState(round_budget=max(1, self._default_round_budget))
            ctx[_SCOPE_STATE_KEY] = fresh
            return fresh
        if self._standalone_state is None:
            self._standalone_state = IterationClosingState(round_budget=max(1, self._default_round_budget))
        return self._standalone_state

    def _resolve_request_state(self, request: ModelRequest[None]) -> IterationClosingState | None:
        bound = _closing_state_var.get()
        if bound is not None:
            return bound
        if self._default_round_budget is None:
            return None
        scope = run_scope(request)
        if scope is not None:
            existing = scope.get(_SCOPE_STATE_KEY)
            if isinstance(existing, IterationClosingState):
                return existing
            fresh = IterationClosingState(round_budget=max(1, self._default_round_budget))
            scope[_SCOPE_STATE_KEY] = fresh
            return fresh
        if self._standalone_state is None:
            self._standalone_state = IterationClosingState(round_budget=max(1, self._default_round_budget))
        return self._standalone_state

    @hook_config(can_jump_to=["end"])
    async def abefore_model(
        self,
        state: AgentState[object],
        runtime: Runtime,
    ) -> dict[str, object] | None:
        _ = state
        closing_state = self._resolve_state(runtime)
        if closing_state is None or closing_state.rounds_used < closing_state.round_budget:
            return None

        _raise_if_cancelled()

        steering = get_steering_token()
        if steering is not None and (steering.has_pending or steering.redirect_requested):
            closing_state.steering_deferred_closing = True
            logger.info(
                "IterationClosingMiddleware: pending steering at round budget (%d/%d) — ending segment without closing call",
                closing_state.rounds_used,
                closing_state.round_budget,
            )
            return {"jump_to": "end"}

        return None

    async def awrap_model_call(
        self,
        request: ModelRequest[None],
        handler: Callable[[ModelRequest[None]], Awaitable[ModelResponse[object]]],
    ) -> ModelResponse[object]:
        closing_state = self._resolve_request_state(request)
        if closing_state is None:
            return await handler(request)

        if closing_state.rounds_used < closing_state.round_budget:
            response = await handler(request)
            if _response_has_tool_calls(response):
                closing_state.rounds_used += 1
            return response

        has_active_goal = await _has_active_goal(request.runtime)
        if not self._enable_in_goal and has_active_goal:
            return await handler(request)

        _raise_if_cancelled()

        # When running in standalone mode without ContextVar binding, expose closing_active via ContextVar
        # during the handler await so stream event handlers suppress any defiant TOOL_START chunks.
        token = _closing_state_var.set(closing_state) if _closing_state_var.get() is None else None
        closing_state.closing_active = True
        try:
            closing_request = _build_closing_request(
                request,
                append_notice=not closing_state.closing_completed,
                strict_retry=False,
            )
            response = await handler(closing_request)

            if _response_has_tool_calls(response):
                _raise_if_cancelled()
                logger.warning(
                    "IterationClosingMiddleware: closing round attempted tool call(s) (%d/%d); retrying once in-place",
                    closing_state.rounds_used,
                    closing_state.round_budget,
                )
                retry_request = _build_closing_request(request, append_notice=True, strict_retry=True)
                response = await handler(retry_request)

            if _response_has_tool_calls(response):
                fallback_text = _closing_fallback_text(request.messages)
                logger.warning(
                    "IterationClosingMiddleware: closing retry still attempted tool call(s); replacing with fallback",
                )
                closing_state.closing_fallback_text = fallback_text
                response = _replace_with_fallback(response, fallback_text)
            else:
                closing_state.closing_fallback_text = None

            closing_state.closing_completed = True
            if has_active_goal:
                closing_state.segment_round_capped = True
                logger.info(
                    "IterationClosingMiddleware: goal segment reached round budget (%d/%d) — marking segment round-capped",
                    closing_state.rounds_used,
                    closing_state.round_budget,
                )
            return response
        except (OperationCancelledError, asyncio.CancelledError):
            raise
        finally:
            closing_state.closing_active = False
            if token is not None:
                _closing_state_var.reset(token)


__all__ = [
    "IterationClosingMiddleware",
    "IterationClosingState",
    "clear_iteration_closing_state",
    "get_iteration_closing_state",
    "is_iteration_closing_active",
    "isolated_iteration_closing_state",
    "reset_iteration_closing_state",
]
