"""Regression tests for HTTP 429/403/400 quota exhaustion vs transient rate limiting.

Covers:
1. Long-period/plan/key quota exhaustion (including messages naming a future reset/wait)
   classifying as ``BILLING`` instead of falling into transient 429 backoff loops.
2. Structured vendor billing codes (OpenCode Go, OpenAI spend limits, Zhipu 1308/1311,
   DashScope Arrearage, Volcengine InvalidSubscription) and Chinese quota phrasing variants.
3. Cerebras per-minute ``token_quota_exceeded`` staying ``RATE_LIMIT`` unless paired with
   explicit billing exhaustion.
4. Non-429 HTTP errors whose message body merely mentions digits ``429`` (e.g. "line 429")
   never being hijacked into ``RATE_LIMIT``.
"""

from __future__ import annotations

import pytest

from myrm_agent_harness.agent.errors.diagnostics import LLMErrorDiagnostic
from myrm_agent_harness.toolkits.llms.errors.classifier import (
    ErrorKind,
    classify_error,
    classify_failover_reason,
    is_http_429_status_text,
    is_quota_exhausted,
)
from myrm_agent_harness.toolkits.llms.errors.error_types import FailoverReason
from tests.support.provider_errors import provider_error


class _HttpStatusError(Exception):
    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(f"Error code: {status_code} - {message}")
        self.status_code = status_code


_BILLING_QUOTA_CASES: dict[str, Exception] = {
    "429_chinese_token_plan_usage_cap_runtime": RuntimeError(
        "Error code: 429 - {'error': {'message': '您已达到 Token Plan 用量上限，请升级套餐或等待下周期恢复'}}"
    ),
    "429_chinese_token_plan_usage_cap_transport": provider_error(
        "minimax",
        429,
        {"error": {"message": "您已达到 Token Plan 用量上限，请升级套餐或等待下周期恢复"}},
    ),
    "429_chinese_quota_cap": provider_error("zhipu", 429, {"error": {"message": "当前账号额度上限已用完"}}),
    "429_chinese_plan_quota_exhausted": provider_error(
        "minimax", 429, {"error": {"message": "当前套餐额度已用完，请升级套餐"}}
    ),
    "429_chinese_monthly_quota_exhausted": provider_error("minimax", 429, {"error": {"message": "本月额度已用完"}}),
    "429_chinese_daily_quota_exhausted": provider_error("minimax", 429, {"error": {"message": "今日配额已用完"}}),
    "429_chinese_plan_usage_hit_cap": provider_error("minimax", 429, {"error": {"message": "您的套餐用量已达上限"}}),
    "429_chinese_token_plan_hit_cap": provider_error("minimax", 429, {"error": {"message": "Token Plan 已达上限"}}),
    "429_chinese_account_quota_hit_cap": provider_error("minimax", 429, {"error": {"message": "当前账号额度已达上限"}}),
    "429_chinese_exceeded_plan_limit": provider_error("minimax", 429, {"error": {"message": "超出套餐限额"}}),
    "429_openrouter_key_limit_exceeded": provider_error(
        "openrouter",
        429,
        {"error": {"message": "Key limit exceeded. Manage it using https://openrouter.ai/settings/keys"}},
    ),
    "403_openrouter_key_limit_exceeded": provider_error(
        "openrouter",
        403,
        {"error": {"message": "Key limit exceeded. Manage it using https://openrouter.ai/settings/keys"}},
    ),
    "429_monthly_usage_limit": _HttpStatusError(429, "Monthly usage limit exceeded for organization"),
    "429_monthly_usage_limit_bare": provider_error("openai", 429, {"error": {"message": "Monthly usage limit"}}),
    "429_monthly_usage_limit_with_resets_at": provider_error(
        "opencode_go",
        429,
        {
            "type": "error",
            "error": {
                "type": "GoUsageLimitError",
                "message": "Monthly usage limit exceeded. Resets at 2027-01-01T00:00:00Z",
            },
        },
    ),
    "429_monthly_plain_with_resets_at": provider_error(
        "minimax",
        429,
        {"error": {"message": "Monthly usage limit exceeded. Resets at 2027-01-01T00:00:00Z"}},
    ),
    "429_weekly_with_resets_at": provider_error(
        "minimax",
        429,
        {"error": {"message": "Weekly usage limit exceeded. Resets at Monday 00:00 UTC."}},
    ),
    "429_token_plan_wait_tomorrow": provider_error(
        "minimax",
        429,
        {"error": {"message": "Token Plan limit exceeded. Please wait until tomorrow or upgrade."}},
    ),
    "429_opencode_free_usage_limit_error": provider_error(
        "opencode_go",
        429,
        {
            "type": "error",
            "error": {
                "type": "FreeUsageLimitError",
                "message": "Free usage limit reached. Resets at 2027-01-01T00:00:00Z",
            },
        },
    ),
    "429_opencode_budget_limit_error": provider_error(
        "opencode_go",
        429,
        {"type": "error", "error": {"type": "BudgetLimitError", "message": "Budget policy reached"}},
    ),
    "429_openai_api_key_spend_limit_exceeded": provider_error(
        "openai",
        429,
        {"error": {"code": "api_key_spend_limit_exceeded", "message": "API key spend cap hit"}},
    ),
    "429_openai_org_spend_limit_exceeded": provider_error(
        "openai",
        429,
        {"error": {"code": "organization_spend_limit_exceeded", "message": "Org spend cap hit"}},
    ),
    "429_openai_project_spend_limit_exceeded": provider_error(
        "openai",
        429,
        {"error": {"code": "project_spend_limit_exceeded", "message": "Project spend cap hit"}},
    ),
    "429_zhipu_code_1308": provider_error(
        "zhipu",
        429,
        {"error": {"code": "1308", "message": "已达到使用上限，请等待重置"}},
    ),
    "429_zhipu_code_1311": provider_error(
        "zhipu",
        429,
        {"code": 1311, "msg": "Model not included in current plan"},
    ),
    "429_zhipu_package_expired": provider_error(
        "zhipu",
        429,
        {"code": 1113, "msg": "Your GLM Coding Plan package has expired."},
    ),
    "400_dashscope_arrearage": provider_error(
        "dashscope",
        400,
        {"code": "Arrearage", "message": "Access denied, please make sure your account is in good standing."},
    ),
    "403_volcengine_invalid_subscription": provider_error(
        "volcengine",
        403,
        {
            "error": {
                "code": "InvalidSubscription",
                "message": "Account does not have a valid coding plan subscription",
            }
        },
    ),
    "429_cerebras_token_quota_with_insufficient_balance": provider_error(
        "cerebras",
        429,
        {"error": {"message": "token_quota_exceeded: insufficient balance on account"}},
    ),
    "429_usage_limit_upgrade_plan": _HttpStatusError(429, "Usage limit exceeded. Please upgrade your plan."),
    "429_reached_account_usage_limit": provider_error(
        "openai", 429, {"error": {"message": "You have reached your account usage limit."}}
    ),
    "429_plan_limit_per_day_exceeded": provider_error(
        "openai",
        429,
        {"error": {"message": "Your plan limit of 100,000 tokens per day has been exceeded."}},
    ),
    "429_exceeded_subscription_limit": _HttpStatusError(429, "Exceeded your subscription limit."),
}

_TRANSIENT_RATE_LIMIT_CASES: dict[str, Exception] = {
    "429_rate_limit_exceeded": _HttpStatusError(429, "Rate limit exceeded"),
    "429_rate_limit_transport": provider_error("openai", 429, {"error": {"message": "Rate limit exceeded"}}),
    "429_tpm_limit_exceeded": _HttpStatusError(429, "TPM limit exceeded"),
    "429_rpm_limit_exceeded": provider_error("openai", 429, {"error": {"message": "RPM limit exceeded"}}),
    "429_cerebras_token_quota_exceeded_per_minute": provider_error(
        "cerebras",
        429,
        {"error": {"code": "token_quota_exceeded", "message": "Too many tokens processed per minute"}},
    ),
    "429_cerebras_token_quota_exceeded_code_only": provider_error(
        "cerebras",
        429,
        {"error": {"code": "token_quota_exceeded", "message": "Token quota exceeded"}},
    ),
    "429_chinese_usage_cap_retry_later": provider_error(
        "minimax", 429, {"error": {"message": "已达用量上限，请稍后重试"}}
    ),
    "429_chinese_per_minute_usage_cap": provider_error("minimax", 429, {"error": {"message": "已触发每分钟用量上限"}}),
    "429_chinese_concurrency_usage_cap": provider_error("minimax", 429, {"error": {"message": "并发请求达到用量上限"}}),
    "429_chinese_plan_per_minute": provider_error("minimax", 429, {"error": {"message": "已达套餐每分钟用量上限"}}),
    "429_usage_limit_try_again_5_min": _HttpStatusError(429, "usage limit exceeded. try again in 5 minutes"),
    "429_plan_limit_per_minute": provider_error(
        "openai",
        429,
        {"error": {"message": "Your plan limit of 60 requests per minute was exceeded."}},
    ),
    "429_usage_limit_for_this_window": provider_error(
        "openai",
        429,
        {"error": {"message": "You have reached your usage limit for this window."}},
    ),
    "429_rate_limit_mentioning_plan_limits_docs": provider_error(
        "openai",
        429,
        {"error": {"message": "Rate limit exceeded. Visit dashboard to view your plan limits."}},
    ),
    "429_rate_limit_mentioning_usage_limits_docs": provider_error(
        "openai",
        429,
        {"error": {"message": "Rate limit exceeded. See usage limits at https://docs.example.com"}},
    ),
    "429_bare_slow_down": provider_error("openai", 429, {"error": {"message": "Slow down"}}),
}

_NON_429_WITH_429_DIGITS_CASES: dict[str, tuple[Exception, FailoverReason, str]] = {
    "http_400_param_line_429": (
        provider_error(
            "openai", 400, {"error": {"type": "invalid_request_error", "message": "Invalid parameter at line 429"}}
        ),
        FailoverReason.FORMAT_ERROR,
        "format_error",
    ),
    "http_400_json_line_429": (
        provider_error(
            "openai", 400, {"error": {"type": "invalid_request_error", "message": "Invalid JSON at line 429"}}
        ),
        FailoverReason.RESPONSE_FORMAT_ERROR,
        "response_format_error",
    ),
    "http_500_batch_429": (
        provider_error("openai", 500, {"error": {"type": "server_error", "message": "Internal failure on batch 429"}}),
        FailoverReason.OVERLOADED,
        "overloaded",
    ),
    "http_401_key_429": (
        provider_error(
            "openai", 401, {"error": {"type": "authentication_error", "message": "Auth failed for key 429"}}
        ),
        FailoverReason.AUTH_PERMANENT,
        "api_key",
    ),
    "http_404_model_not_found_429": (
        provider_error("openai", 404, {"error": {"message": "Model not found: deployment-429"}}),
        FailoverReason.MODEL_NOT_FOUND,
        "model",
    ),
    "http_404_entity_429": (
        provider_error("openai", 404, {"error": {"message": "Deployment 429 not found"}}),
        FailoverReason.UNKNOWN,
        "unknown",
    ),
}


@pytest.mark.parametrize("exc", _BILLING_QUOTA_CASES.values(), ids=_BILLING_QUOTA_CASES.keys())
def test_plan_and_key_quota_classifies_as_billing(exc: Exception) -> None:
    assert classify_failover_reason(exc) == FailoverReason.BILLING
    assert classify_error(exc) == ErrorKind.BILLING
    assert is_quota_exhausted(exc) is True
    assert LLMErrorDiagnostic.diagnose(exc, locale="en").error_type == "billing"


@pytest.mark.parametrize("exc", _TRANSIENT_RATE_LIMIT_CASES.values(), ids=_TRANSIENT_RATE_LIMIT_CASES.keys())
def test_transient_429_rate_limits_stay_rate_limit(exc: Exception) -> None:
    assert classify_failover_reason(exc) == FailoverReason.RATE_LIMIT
    assert classify_error(exc) == ErrorKind.RATE_LIMIT
    assert is_quota_exhausted(exc) is False
    assert LLMErrorDiagnostic.diagnose(exc, locale="en").error_type == "rate_limit"


@pytest.mark.parametrize(
    ("exc", "expected_reason", "expected_diag"),
    _NON_429_WITH_429_DIGITS_CASES.values(),
    ids=_NON_429_WITH_429_DIGITS_CASES.keys(),
)
def test_non_429_http_errors_mentioning_429_are_never_hijacked_as_rate_limit(
    exc: Exception,
    expected_reason: FailoverReason,
    expected_diag: str,
) -> None:
    assert classify_failover_reason(exc) == expected_reason
    assert is_quota_exhausted(exc) is False
    assert LLMErrorDiagnostic.diagnose(exc, locale="en").error_type == expected_diag


def test_http_429_status_text_anchors_status_context() -> None:
    assert is_http_429_status_text("429 Too Many Requests") is True
    assert is_http_429_status_text("Error code: 429 - Slow down") is True
    assert is_http_429_status_text("HTTP 429") is True
    assert is_http_429_status_text('{"code": 429}') is True
    assert is_http_429_status_text("Invalid JSON syntax at line 429") is False
    assert is_http_429_status_text("listening on port 4290") is False
