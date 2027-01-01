"""LLM error processing layer: three-tier error classification, fault-tolerant calls, and standardized exception handling."""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from myrm_agent_harness.toolkits.llms.errors.classifier import (
        ErrorKind,
        classify_error,
        classify_failover_reason,
        extract_retry_after,
        is_context_overflow,
        is_payload_overflow,
        is_quota_exhausted,
    )
    from myrm_agent_harness.toolkits.llms.errors.error_types import (
        FailoverReason,
        ProbePolicy,
        RecoverabilityLevel,
        get_probe_policy,
        should_allow_probe,
    )
    from myrm_agent_harness.toolkits.llms.errors.exceptions import EgressChallengeBlockedError, MyrmLLMError
    from myrm_agent_harness.toolkits.llms.errors.resilient import resilient_llm_call

_EXPORTS: dict[str, tuple[str, str]] = {
    "EgressChallengeBlockedError": ("myrm_agent_harness.toolkits.llms.errors.exceptions", "EgressChallengeBlockedError"),
    "ErrorKind": ("myrm_agent_harness.toolkits.llms.errors.classifier", "ErrorKind"),
    "FailoverReason": ("myrm_agent_harness.toolkits.llms.errors.error_types", "FailoverReason"),
    "MyrmLLMError": ("myrm_agent_harness.toolkits.llms.errors.exceptions", "MyrmLLMError"),
    "ProbePolicy": ("myrm_agent_harness.toolkits.llms.errors.error_types", "ProbePolicy"),
    "RecoverabilityLevel": ("myrm_agent_harness.toolkits.llms.errors.error_types", "RecoverabilityLevel"),
    "classify_error": ("myrm_agent_harness.toolkits.llms.errors.classifier", "classify_error"),
    "classify_failover_reason": ("myrm_agent_harness.toolkits.llms.errors.classifier", "classify_failover_reason"),
    "extract_retry_after": ("myrm_agent_harness.toolkits.llms.errors.classifier", "extract_retry_after"),
    "get_probe_policy": ("myrm_agent_harness.toolkits.llms.errors.error_types", "get_probe_policy"),
    "is_context_overflow": ("myrm_agent_harness.toolkits.llms.errors.classifier", "is_context_overflow"),
    "is_payload_overflow": ("myrm_agent_harness.toolkits.llms.errors.classifier", "is_payload_overflow"),
    "is_quota_exhausted": ("myrm_agent_harness.toolkits.llms.errors.classifier", "is_quota_exhausted"),
    "resilient_llm_call": ("myrm_agent_harness.toolkits.llms.errors.resilient", "resilient_llm_call"),
    "should_allow_probe": ("myrm_agent_harness.toolkits.llms.errors.error_types", "should_allow_probe"),
}

__all__ = [
    "EgressChallengeBlockedError",
    "ErrorKind",
    "FailoverReason",
    "MyrmLLMError",
    "ProbePolicy",
    "RecoverabilityLevel",
    "classify_error",
    "classify_failover_reason",
    "extract_retry_after",
    "get_probe_policy",
    "is_context_overflow",
    "is_payload_overflow",
    "is_quota_exhausted",
    "resilient_llm_call",
    "should_allow_probe",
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
