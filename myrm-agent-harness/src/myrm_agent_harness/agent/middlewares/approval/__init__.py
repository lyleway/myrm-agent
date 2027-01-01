"""Tool approval subsystem — Human-in-the-Loop approval flow.

Provides batch tool-call approval via LangGraph interrupt() mechanism,
with rate limiting, denial tracking, allowlist management, and optional
LLM-based security review (Layer 4.5).

Components:
- middleware: ToolApprovalMiddleware (after_model hook that asks the person and applies the answers)
- evaluation: ApprovalEvaluationMiddleware (after_model hook that judges the tool calls once, before anyone is asked)
- batch_processor: Batch evaluation, interrupt payload construction, decision application
- helpers: Denial counter, allowlist helpers
- rate_limiter: Sliding-window rate limiter for approval requests
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from myrm_agent_harness.agent.middlewares._session_context import (
        get_event_logger,
        set_agent_id,
        set_approval_session,
        set_approval_user_id,
        set_event_logger,
        set_security_config,
        set_workspace_root,
    )
    from myrm_agent_harness.agent.middlewares.approval.batch_processor import register_security_reviewer
    from myrm_agent_harness.agent.middlewares.approval.evaluation import ApprovalEvaluationMiddleware
    from myrm_agent_harness.agent.middlewares.approval.helpers import (
        ThresholdBreach,
        add_to_allowlist_if_needed,
        is_threshold_breached,
        record_approval,
        record_denial,
        reset_denial_counter,
    )
    from myrm_agent_harness.agent.middlewares.approval.middleware import ToolApprovalMiddleware
    from myrm_agent_harness.agent.middlewares.approval.rate_limiter import (
        ApprovalRateLimiter,
        get_approval_rate_limiter,
    )

_EXPORTS: dict[str, tuple[str, str]] = {
    "ApprovalEvaluationMiddleware": ("myrm_agent_harness.agent.middlewares.approval.evaluation", "ApprovalEvaluationMiddleware"),
    "ApprovalRateLimiter": ("myrm_agent_harness.agent.middlewares.approval.rate_limiter", "ApprovalRateLimiter"),
    "ThresholdBreach": ("myrm_agent_harness.agent.middlewares.approval.helpers", "ThresholdBreach"),
    "ToolApprovalMiddleware": ("myrm_agent_harness.agent.middlewares.approval.middleware", "ToolApprovalMiddleware"),
    "add_to_allowlist_if_needed": ("myrm_agent_harness.agent.middlewares.approval.helpers", "add_to_allowlist_if_needed"),
    "get_approval_rate_limiter": ("myrm_agent_harness.agent.middlewares.approval.rate_limiter", "get_approval_rate_limiter"),
    "get_event_logger": ("myrm_agent_harness.agent.middlewares._session_context", "get_event_logger"),
    "is_threshold_breached": ("myrm_agent_harness.agent.middlewares.approval.helpers", "is_threshold_breached"),
    "record_approval": ("myrm_agent_harness.agent.middlewares.approval.helpers", "record_approval"),
    "record_denial": ("myrm_agent_harness.agent.middlewares.approval.helpers", "record_denial"),
    "register_security_reviewer": ("myrm_agent_harness.agent.middlewares.approval.batch_processor", "register_security_reviewer"),
    "reset_denial_counter": ("myrm_agent_harness.agent.middlewares.approval.helpers", "reset_denial_counter"),
    "set_agent_id": ("myrm_agent_harness.agent.middlewares._session_context", "set_agent_id"),
    "set_approval_session": ("myrm_agent_harness.agent.middlewares._session_context", "set_approval_session"),
    "set_approval_user_id": ("myrm_agent_harness.agent.middlewares._session_context", "set_approval_user_id"),
    "set_event_logger": ("myrm_agent_harness.agent.middlewares._session_context", "set_event_logger"),
    "set_security_config": ("myrm_agent_harness.agent.middlewares._session_context", "set_security_config"),
    "set_workspace_root": ("myrm_agent_harness.agent.middlewares._session_context", "set_workspace_root"),
}

__all__ = [
    "ApprovalEvaluationMiddleware",
    "ApprovalRateLimiter",
    "ThresholdBreach",
    "ToolApprovalMiddleware",
    "add_to_allowlist_if_needed",
    "get_approval_rate_limiter",
    "get_event_logger",
    "is_threshold_breached",
    "record_approval",
    "record_denial",
    "register_security_reviewer",
    "reset_denial_counter",
    "set_agent_id",
    "set_approval_session",
    "set_approval_user_id",
    "set_event_logger",
    "set_security_config",
    "set_workspace_root",
]


def __getattr__(name: str) -> object:
    try:
        module_name, attr_name = _EXPORTS[name]
    except KeyError as exc:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}") from exc

    value = getattr(import_module(module_name), attr_name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(__all__ + [name for name in globals() if not name.startswith("_")]))
