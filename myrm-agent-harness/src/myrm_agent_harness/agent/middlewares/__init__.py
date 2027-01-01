"""Agent middleware system.

[OUTPUT]
- create_context_pipeline_middleware(): 上下文管道中间件工厂函数
- debug_logger_middleware: 调试日志中间件
- tool_interceptor_middleware: 工具拦截中间件
- ToolConflictGateMiddleware: 工具冲突闸门中间件类
- PlanConfirmMiddleware: Plan-phase HITL 中间件类
- reset_plan_confirm_state(): 重置 plan confirm 状态
- ValidationResult: 验证结果数据类（security 模块的再导出）
- validate_tool_result(): 工具结果验证函数（security 模块的再导出）

[POS]
Agent middleware system exports. Provides the complete middleware stack (context management, debug logging, tool interception).

"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from myrm_agent_harness.agent.middlewares._session_context import get_delegation_token
    from myrm_agent_harness.agent.middlewares.advisor_risk_trigger_router import (
        AdvisorRiskTriggerRouter,
        RiskTriggerDecision,
        RiskTriggerReason,
        is_unrecoverable_fatal_error,
    )
    from myrm_agent_harness.agent.middlewares.approval import ApprovalRateLimiter, get_approval_rate_limiter
    from myrm_agent_harness.agent.middlewares.completion import CompletionGuard, reset_completion_guard
    from myrm_agent_harness.agent.middlewares.concurrency.tool_conflict_gate import ToolConflictGateMiddleware
    from myrm_agent_harness.agent.middlewares.context_pipeline.context_pipeline_middleware import (
        create_context_pipeline_middleware,
    )
    from myrm_agent_harness.agent.middlewares.debug_logger_middleware import debug_logger_middleware
    from myrm_agent_harness.agent.middlewares.guardrails import GuardrailMiddleware, SkillBoundaryProvider
    from myrm_agent_harness.agent.middlewares.moa_advisor_middleware import create_moa_advisor_middleware
    from myrm_agent_harness.agent.middlewares.plan_confirm_middleware import (
        PlanConfirmMiddleware,
        reset_plan_confirm_state,
    )
    from myrm_agent_harness.agent.middlewares.progress_middleware import progress_middleware
    from myrm_agent_harness.agent.middlewares.rate_limit import RateLimitMiddleware
    from myrm_agent_harness.agent.middlewares.replan_middleware import (
        ReplanMiddleware,
        get_max_consecutive_replan_errors,
        get_replan_error_summary,
        reset_replan_attempts,
    )
    from myrm_agent_harness.agent.middlewares.tooling.tool_interceptor_middleware import (
        reset_loop_guard,
        tool_interceptor_middleware,
    )
    from myrm_agent_harness.agent.security.detection.tool_result_validator import ValidationResult, validate_tool_result

_EXPORTS: dict[str, tuple[str, str]] = {
    "AdvisorRiskTriggerRouter": ("myrm_agent_harness.agent.middlewares.advisor_risk_trigger_router", "AdvisorRiskTriggerRouter"),
    "ApprovalRateLimiter": ("myrm_agent_harness.agent.middlewares.approval", "ApprovalRateLimiter"),
    "CompletionGuard": ("myrm_agent_harness.agent.middlewares.completion", "CompletionGuard"),
    "GuardrailMiddleware": ("myrm_agent_harness.agent.middlewares.guardrails", "GuardrailMiddleware"),
    "PlanConfirmMiddleware": ("myrm_agent_harness.agent.middlewares.plan_confirm_middleware", "PlanConfirmMiddleware"),
    "RateLimitMiddleware": ("myrm_agent_harness.agent.middlewares.rate_limit", "RateLimitMiddleware"),
    "ReplanMiddleware": ("myrm_agent_harness.agent.middlewares.replan_middleware", "ReplanMiddleware"),
    "RiskTriggerDecision": ("myrm_agent_harness.agent.middlewares.advisor_risk_trigger_router", "RiskTriggerDecision"),
    "RiskTriggerReason": ("myrm_agent_harness.agent.middlewares.advisor_risk_trigger_router", "RiskTriggerReason"),
    "SkillBoundaryProvider": ("myrm_agent_harness.agent.middlewares.guardrails", "SkillBoundaryProvider"),
    "ValidationResult": ("myrm_agent_harness.agent.security.detection.tool_result_validator", "ValidationResult"),
    "create_context_pipeline_middleware": ("myrm_agent_harness.agent.middlewares.context_pipeline.context_pipeline_middleware", "create_context_pipeline_middleware"),
    "create_moa_advisor_middleware": ("myrm_agent_harness.agent.middlewares.moa_advisor_middleware", "create_moa_advisor_middleware"),
    "ToolConflictGateMiddleware": ("myrm_agent_harness.agent.middlewares.concurrency.tool_conflict_gate", "ToolConflictGateMiddleware"),
    "debug_logger_middleware": ("myrm_agent_harness.agent.middlewares.debug_logger_middleware", "debug_logger_middleware"),
    "get_approval_rate_limiter": ("myrm_agent_harness.agent.middlewares.approval", "get_approval_rate_limiter"),
    "get_delegation_token": ("myrm_agent_harness.agent.middlewares._session_context", "get_delegation_token"),
    "get_max_consecutive_replan_errors": ("myrm_agent_harness.agent.middlewares.replan_middleware", "get_max_consecutive_replan_errors"),
    "get_replan_error_summary": ("myrm_agent_harness.agent.middlewares.replan_middleware", "get_replan_error_summary"),
    "is_unrecoverable_fatal_error": ("myrm_agent_harness.agent.middlewares.advisor_risk_trigger_router", "is_unrecoverable_fatal_error"),
    "progress_middleware": ("myrm_agent_harness.agent.middlewares.progress_middleware", "progress_middleware"),
    "reset_completion_guard": ("myrm_agent_harness.agent.middlewares.completion", "reset_completion_guard"),
    "reset_loop_guard": ("myrm_agent_harness.agent.middlewares.tooling.tool_interceptor_middleware", "reset_loop_guard"),
    "reset_plan_confirm_state": ("myrm_agent_harness.agent.middlewares.plan_confirm_middleware", "reset_plan_confirm_state"),
    "reset_replan_attempts": ("myrm_agent_harness.agent.middlewares.replan_middleware", "reset_replan_attempts"),
    "tool_interceptor_middleware": ("myrm_agent_harness.agent.middlewares.tooling.tool_interceptor_middleware", "tool_interceptor_middleware"),
    "validate_tool_result": ("myrm_agent_harness.agent.security.detection.tool_result_validator", "validate_tool_result"),
}

__all__ = [
    "AdvisorRiskTriggerRouter",
    "ApprovalRateLimiter",
    "CompletionGuard",
    "GuardrailMiddleware",
    "PlanConfirmMiddleware",
    "RateLimitMiddleware",
    "ReplanMiddleware",
    "RiskTriggerDecision",
    "RiskTriggerReason",
    "SkillBoundaryProvider",
    "ValidationResult",
    "create_context_pipeline_middleware",
    "create_moa_advisor_middleware",
    "ToolConflictGateMiddleware",
    "debug_logger_middleware",
    "get_approval_rate_limiter",
    "get_delegation_token",
    "get_max_consecutive_replan_errors",
    "get_replan_error_summary",
    "is_unrecoverable_fatal_error",
    "progress_middleware",
    "reset_completion_guard",
    "reset_loop_guard",
    "reset_plan_confirm_state",
    "reset_replan_attempts",
    "tool_interceptor_middleware",
    "validate_tool_result",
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
