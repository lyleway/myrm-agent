"""Regression tests for HTTP 429/403 plan/key quota exhaustion vs transient rate limiting.

Verifies that plan/key/account usage-exhaustion messages returned with HTTP 429 or 403 are not
shadowed by the generic `429` rate-limit regex, while standard RPM/TPM/rate-limit throttles and
transient Chinese/English usage-limit messages remain ``RATE_LIMIT``.
"""

from __future__ import annotations

import pytest

from myrm_agent_harness.toolkits.llms.errors.classifier import (
    ErrorKind,
    classify_error,
    classify_failover_reason,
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
    "429_chinese_usage_cap_retry_later": provider_error(
        "minimax", 429, {"error": {"message": "已达用量上限，请稍后重试"}}
    ),
    "429_chinese_per_minute_usage_cap": provider_error("minimax", 429, {"error": {"message": "已触发每分钟用量上限"}}),
    "429_chinese_concurrency_usage_cap": provider_error("minimax", 429, {"error": {"message": "并发请求达到用量上限"}}),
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
}


@pytest.mark.parametrize("exc", _BILLING_QUOTA_CASES.values(), ids=_BILLING_QUOTA_CASES.keys())
def test_plan_and_key_quota_429_or_403_classifies_as_billing(exc: Exception) -> None:
    assert classify_failover_reason(exc) == FailoverReason.BILLING
    assert classify_error(exc) == ErrorKind.BILLING
    assert is_quota_exhausted(exc) is True


@pytest.mark.parametrize("exc", _TRANSIENT_RATE_LIMIT_CASES.values(), ids=_TRANSIENT_RATE_LIMIT_CASES.keys())
def test_transient_429_rate_limits_stay_rate_limit(exc: Exception) -> None:
    assert classify_failover_reason(exc) == FailoverReason.RATE_LIMIT
    assert classify_error(exc) == ErrorKind.RATE_LIMIT
    assert is_quota_exhausted(exc) is False
