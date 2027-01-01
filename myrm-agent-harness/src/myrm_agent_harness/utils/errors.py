"""错误处理工具模块

1. 本文件的 INPUT/OUTPUT/POS 注释

[INPUT]
- langchain_core.messages::BaseMessage (POS: LangChain 消息类型)
- core.security.redact::redact_closed_text, redact_for_llm, redact_sensitive_text (POS: Public facade of the redaction domain)

[OUTPUT]
- ToolErrorCategory: 工具失败的规范类别（步骤红框与警告的文案、归因方都按它判定）
- ToolError: Agent 工具执行错误（诊断信息 + error_category property + format_for_llm 协议）
- format_error_message(): 格式化异常信息
- log_and_format_error(): 记录日志并格式化异常信息
- ModelOutputValidator: 模型输出验证器

[POS]
Framework-level error handling. Defines ToolError (implementing format_for_llm protocol) and ModelOutputValidator for structured error reporting.

"""

from __future__ import annotations

import enum
import logging
import traceback

from myrm_agent_harness.core.security.redact import (
    redact_closed_text,
    redact_for_llm,
    redact_sensitive_text,
)

logger = logging.getLogger(__name__)

# ============================================================================
# Agent 工具异常类
# ============================================================================


# Not StrEnum: that changes ``str(member)`` from "ToolErrorCategory.X" to "x" for the call sites that attach the
# member itself, such as the guardrail middleware.
class ToolErrorCategory(str, enum.Enum):  # noqa: UP042
    """Canonical error category for tool execution and guard errors."""

    # --- Code execution errors ---
    TIMEOUT = "timeout"
    OOM = "oom"
    NOT_FOUND = "not_found"
    SANDBOX_RO = "sandbox_ro"
    NETWORK_BLOCKED = "network_blocked"
    PERMISSION_DENIED = "permission_denied"
    SYNTAX = "syntax"
    IMPORT = "import"
    UNKNOWN = "unknown"

    # --- Tool guard / policy errors ---
    OUTPUT_LIMIT = "output_limit"
    LOOP_GUARD = "loop_guard"
    SANDBOX_BOUNDARY = "sandbox_boundary"
    TURN_BUDGET_GUARD = "turn_budget_guard"
    STEERING = "steering"
    INVALID_TOOL = "invalid_tool"
    TRUST_ATTENUATION = "trust_attenuation"
    PII_GUARD = "pii_guard"
    CIRCUIT_BREAKER = "circuit_breaker"
    ESTOP = "estop"
    HOOK_BLOCKED = "hook_blocked"

    # --- Middleware / lifecycle ---
    CONTEXT_VALIDATION = "context_validation"
    POST_HOOK_BLOCKED = "post_hook_blocked"
    TOOL_CANCELLED = "tool_cancelled"
    GUARDRAIL_BLOCKED = "guardrail_blocked"

    # --- ExecutionResult post-classification ---
    OOM_KILLED = "oom_killed"
    EXECUTION_FAILURE = "execution_failure"
    SEGFAULT = "segfault"
    SIGNAL_TERMINATED = "signal_terminated"
    NONZERO_EXIT = "nonzero_exit"

    # --- Benchmark decontamination (web tool content policy) ---
    BENCHMARK_BLOCKED = "benchmark_blocked"

    # --- Approval refusals: the call never ran because someone or something refused it ---
    POLICY_DENIED = "policy_denied"
    USER_DECLINED = "user_declined"
    APPROVAL_TIMEOUT = "approval_timeout"

    # --- The credential or configuration a tool runs on is what failed: only its owner can fix it ---
    CONFIG_OR_AUTH = "config_or_auth"

    # --- The run's own call budget was spent: the call was refused before it ran and nothing is broken ---
    TOOL_CALL_LIMIT = "tool_call_limit"


class ToolError(Exception):
    """Agent 工具执行错误（诊断信息 + 修复建议 + format_for_llm 协议）。

    执行器（tool_executor）接到它时通过 ``format_for_llm()`` 取结构化错误信息传给 LLM，
    使其能基于诊断上下文做出恢复决策；默认配置下 ReplanMiddleware 先接住它，模型读到的是
    ``str(e)``，结果只带归因不是 harness_tool 的 ``error_category``。

    Attributes:
        message: 错误消息（技术细节）
        user_hint: 给 LLM 的提示（如何修复或重试）
        diagnostic_info: 诊断信息（错误分类、上下文、根因分析）
        recovery_suggestions: 修复建议列表（按优先级排序）
        error_code: 错误代码（用于分类和统计）
        error_category: Structured category from ``diagnostic_info["error_category"]``

    Example:
        >>> raise ToolError(
        ...     message="Container exited with code 255",
        ...     user_hint="You may have used a return value with an unclear structure.",
        ...     diagnostic_info={
        ...         "error_category": "execution_failure",
        ...         "exit_code": 255,
        ...         "last_output": "...",
        ...     },
        ...     recovery_suggestions=[
        ...         "Check if the return value is JSON serializable",
        ...         "Verify the command syntax is correct",
        ...         "Try running the command with simpler arguments",
        ...     ],
        ...     error_code="SANDBOX_EXIT_255",
        ... )
    """

    def __init__(
        self,
        message: str,
        user_hint: str = "",
        *,
        diagnostic_info: dict[str, object] | None = None,
        recovery_suggestions: list[str] | None = None,
        error_code: str | None = None,
    ):
        # Redact at construction: tool errors reach the LLM as str(e) via
        # LangGraph's default tool-error propagation, so the message itself is the
        # last line of defense against credential leakage (OAuth codes, API keys). A message that stops inside a
        # private key leaves it closed, so the hint and the diagnostics that ``format_for_llm`` puts behind it are
        # not masked with the key by the pass that follows.
        message = redact_closed_text(message)
        super().__init__(message)
        self.user_hint = redact_closed_text(user_hint) if user_hint else ""
        self.diagnostic_info = diagnostic_info or {}
        self.recovery_suggestions = recovery_suggestions or []
        self.error_code = error_code

    @property
    def error_category(self) -> str | None:
        """Structured error category for SSE, metrics, and frontend badges."""
        raw = self.diagnostic_info.get("error_category")
        return raw if isinstance(raw, str) and raw else None

    def format_for_llm(self) -> str:
        """Format error for LLM consumption with full diagnostic context.

        Credentials embedded in the message or diagnostics (OAuth codes in URLs,
        API keys, token fragments) are redacted before the text reaches the LLM.
        """
        parts = [f"Error: {redact_closed_text(self.args[0])}"]

        if self.error_code:
            parts.append(f"Error Code: {self.error_code}")

        if self.user_hint:
            parts.append(f"\nHint: {redact_closed_text(self.user_hint)}")

        if self.diagnostic_info:
            parts.append("\nDiagnostic Info:")
            for key, value in self.diagnostic_info.items():
                parts.append(f" - {key}: {redact_for_llm(value)}")

        if self.recovery_suggestions:
            parts.append("\nRecovery Suggestions:")
            for index, suggestion in enumerate(self.recovery_suggestions, 1):
                parts.append(f"  {index}. {_redact_suggestion(suggestion)}")

        return "\n".join(parts)


# ============================================================================
# 错误格式化工具
# ============================================================================


def _redact_suggestion(suggestion: str) -> str:
    """Redact credentials from a recovery suggestion before it reaches the LLM."""
    return redact_closed_text(suggestion)


def format_error_message(exception: Exception, context: str = "", include_traceback: bool = False) -> str:
    """格式化异常信息

    Args:
        exception: 异常对象
        context: 错误上下文描述
        include_traceback: 是否包含堆栈跟踪信息

    Returns:
        格式化后的错误信息字符串
    """
    error_type = type(exception).__name__
    error_msg = str(exception)

    if not error_msg or error_msg.strip() == "":
        error_msg = repr(exception)

    if not error_msg or error_msg.strip() == "":
        error_msg = f"{error_type} occurred"

    error_msg = redact_closed_text(error_msg)

    if context:
        formatted_error = f"{context} - {error_type}: {error_msg}"
    else:
        formatted_error = f"{error_type}: {error_msg}"

    if include_traceback:
        tb = traceback.format_exc()
        formatted_error += f"\nStack trace:\n{tb}"

    return redact_sensitive_text(formatted_error)


def log_and_format_error(
    exception: Exception,
    context: str = "",
    include_traceback: bool = False,
) -> str:
    """记录日志并格式化异常信息

    Args:
        exception: 异常对象
        context: 错误上下文描述
        include_traceback: 是否包含堆栈跟踪信息

    Returns:
        格式化后的错误信息字符串
    """
    formatted_error = format_error_message(exception, context, include_traceback)
    logger.warning(formatted_error)

    return formatted_error


# ============================================================================
# 模型输出验证
# ============================================================================


class ModelOutputValidator:
    """模型输出验证器 - 统一检测和处理模型输出异常"""

    @staticmethod
    def validate_model_output(output_data: object) -> dict[str, object]:
        """验证模型输出，返回验证结果

        Args:
            output_data: 模型输出数据

        Returns:
            Dict包含: has_content, has_tool_calls, extracted_text, is_valid, error_msg
        """
        has_content = False
        has_tool_calls = False
        extracted_text = ""
        error_msg = None

        try:
            from langchain_core.messages import BaseMessage

            if isinstance(output_data, BaseMessage):
                content_payload = output_data.content
                if isinstance(content_payload, str):
                    extracted_text = content_payload
                elif isinstance(content_payload, list):
                    extracted_text = " ".join(map(str, content_payload))
                else:
                    extracted_text = str(content_payload)

                has_tool_calls = bool(getattr(output_data, "tool_calls", None))

            elif isinstance(output_data, str):
                extracted_text = output_data

            else:
                extracted_text = str(output_data)
                if hasattr(output_data, "tool_calls"):
                    has_tool_calls = bool(getattr(output_data, "tool_calls", None))

            has_content = bool(extracted_text and extracted_text.strip())
            is_valid = has_content or has_tool_calls

            if not is_valid:
                error_msg = "This model may have limited support for tool invocation capabilities"

        except Exception as e:
            error_msg = f"Model output validation failed: {e!s}"
            is_valid = False

        return {
            "has_content": has_content,
            "has_tool_calls": has_tool_calls,
            "extracted_text": extracted_text,
            "is_valid": is_valid,
            "error_msg": error_msg,
        }

    @staticmethod
    def create_model_capability_error() -> RuntimeError:
        """创建模型能力不足的标准错误"""
        return RuntimeError("This model may have limited support for tool invocation capabilities")
