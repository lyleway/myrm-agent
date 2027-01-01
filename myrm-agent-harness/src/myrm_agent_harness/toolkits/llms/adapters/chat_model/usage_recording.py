"""Token-usage recording shared by the sync and async TransportChatModel paths.

The adapter records usage, cost, cache savings and latency itself (the transport has no callbacks);
streaming and non-streaming calls go through the same code so both paths
converge on the request-scoped ``TokenTracker`` and the audit ledger. Keeping it out
of the generation mixins leaves those files purely about the provider call.

[INPUT]
- adapters.streaming::normalize_usage (POS: usage object normalization)
- utils.token_economics.cost_engine::compute_cost_by_tokens (POS: 按 token 计价，同一次计价给出缓存节省额)
- utils.token_economics.usage_fields::extract_cost_tokens (POS: prompt/completion/cache 字段唯一读取入口)
- utils.token_economics.tracker::record_token_usage, append_to_ledger, record_finish_reason (POS: 请求级追踪与审计账本)

[OUTPUT]
- record_usage(): 记录一次调用的 usage、成本、缓存节省额与延迟，并写入审计账本
- record_non_stream_usage(): 非流式响应的 finish_reason + usage 记录

[POS]
Usage accounting for the TransportChatModel adapter. Dependency-injected like the generation
helpers: callers pass the owner (``self``) so the model identity used for pricing comes
from the same instance that made the request.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from typing import Protocol

logger = logging.getLogger(__name__)

_TRUNCATION_MIN_SENT_TOKENS = 4096
_TRUNCATION_RATIO_THRESHOLD = 0.60


def _is_local_or_custom_endpoint(owner: object, model_name: str | None) -> bool:
    """True for local/private-network endpoints or unmapped custom gateways (excludes standard built-in cloud URLs)."""
    from myrm_agent_harness.core.config.model_identity import ResolvedModelMetadata
    from myrm_agent_harness.toolkits.llms.catalog import is_builtin_cloud_provider
    from myrm_agent_harness.toolkits.llms.core.llm import _is_local_endpoint, _is_ollama_endpoint

    api_base_raw = getattr(owner, "api_base", None) or getattr(owner, "base_url", None)
    api_base = str(api_base_raw).strip() if isinstance(api_base_raw, str) else ""
    if _is_local_endpoint(api_base) or _is_ollama_endpoint(api_base or None, model_name):
        return True

    meta = getattr(owner, "resolved_metadata", None)
    provider_id: str | None = None
    if isinstance(meta, ResolvedModelMetadata) and meta.identity is not None and meta.identity.provider_id:
        provider_id = meta.identity.provider_id
    else:
        custom_provider = getattr(owner, "custom_llm_provider", None)
        if isinstance(custom_provider, str) and custom_provider.strip():
            provider_id = custom_provider.strip()
        elif model_name and "/" in model_name:
            provider_id = model_name.split("/", 1)[0].strip() or None

    return bool(api_base and not is_builtin_cloud_provider(provider_id))


def _maybe_log_same_turn_truncation(
    owner: object,
    *,
    prompt_tokens: int,
    sent_estimated_tokens: int | None,
    model_name: str | None,
) -> bool:
    """Emit a structured backend diagnostic warning when a local/custom endpoint likely truncated the prompt silently.

    Compares only same-turn ``sent_estimated_tokens`` against provider-reported ``prompt_tokens``.
    Zero/missing ``prompt_tokens`` is treated as unknown (never triggers false positives on older Ollama versions).
    Never emits user-facing UI alerts.
    """
    if sent_estimated_tokens is None or sent_estimated_tokens < _TRUNCATION_MIN_SENT_TOKENS:
        return False
    if prompt_tokens <= 0:
        return False
    if not _is_local_or_custom_endpoint(owner, model_name):
        return False
    ratio = prompt_tokens / sent_estimated_tokens
    if ratio >= _TRUNCATION_RATIO_THRESHOLD:
        return False

    api_base = getattr(owner, "api_base", None) or getattr(owner, "base_url", None) or ""
    logger.warning(
        "Possible silent prompt truncation on local/custom endpoint "
        "(model=%s, api_base=%s, sent_estimated_tokens=%d, returned_prompt_tokens=%d, ratio=%.2f)",
        model_name or "unknown",
        str(api_base),
        sent_estimated_tokens,
        prompt_tokens,
        ratio,
    )
    return True


class _ModelIdentity(Protocol):
    """The aggregate ``TransportChatModel`` attributes this module reads for pricing."""

    @property
    def model(self) -> str: ...


def record_usage(
    owner: _ModelIdentity,
    usage: object,
    *,
    model_name: str = "",
    duration_ms: float | None = None,
    ttft_ms: float | None = None,
    finish_reason: str = "",
    sent_estimated_tokens: int | None = None,
) -> None:
    """Record token usage, cost, cache savings, and latency for an LLM response.

    Args:
        owner: the model instance the request ran on (pricing falls back to it).
        usage: usage object from the response / final stream chunk; ``None`` when the provider reported none, which
            still records the call (zero tokens) so its count, latency and finish reason are not lost.
        model_name: Model identifier for per-model attribution.
        duration_ms: Total call duration (request start to completion).
        ttft_ms: Time to first token (streaming only).
        finish_reason: Model's finish reason (stop, tool_calls, max_tokens, etc.).
    """
    from myrm_agent_harness.core.config.model_identity import ResolvedModelMetadata
    from myrm_agent_harness.toolkits.llms.adapters.streaming import normalize_usage
    from myrm_agent_harness.utils.token_economics.cost_engine import (
        compute_cost_by_tokens,
    )
    from myrm_agent_harness.utils.token_economics.tracker import (
        append_to_ledger,
        record_token_usage,
    )
    from myrm_agent_harness.utils.token_economics.usage_fields import extract_cost_tokens

    usage_dict = normalize_usage(usage)
    resolved_model = model_name or None
    meta = getattr(owner, "resolved_metadata", None)
    if isinstance(meta, ResolvedModelMetadata) and meta.identity is not None:
        request_model: str | None = meta.identity.qualified_id
        custom_provider: str | None = meta.identity.provider_id or None
    else:
        request_model = getattr(owner, "model_name", None) or getattr(owner, "model", None)
        custom_provider = getattr(owner, "custom_llm_provider", None)

    prompt_tokens, completion_tokens, cached_tokens, cache_write_tokens = extract_cost_tokens(usage_dict)

    _maybe_log_same_turn_truncation(
        owner,
        prompt_tokens=prompt_tokens,
        sent_estimated_tokens=sent_estimated_tokens,
        model_name=request_model or resolved_model,
    )

    cost_result = compute_cost_by_tokens(
        resolved_model,
        prompt_tokens,
        completion_tokens,
        cache_read_tokens=cached_tokens,
        cache_write_tokens=cache_write_tokens,
        custom_llm_provider=custom_provider,
        request_model=request_model,
        pricing_override=meta.pricing if isinstance(meta, ResolvedModelMetadata) else None,
    )

    record_token_usage(
        usage_dict,
        model_name=resolved_model,
        duration_ms=duration_ms,
        ttft_ms=ttft_ms,
        cost_usd=cost_result.usd,
        cost_status=cost_result.status,
        cache_savings_usd=cost_result.cache_savings_usd,
    )
    append_to_ledger(
        usage_dict,
        resolved_model,
        duration_ms,
        cost_result.usd,
        cache_savings_usd=cost_result.cache_savings_usd,
        ttft_ms=ttft_ms,
        finish_reason=finish_reason,
    )


def record_non_stream_usage(
    owner: _ModelIdentity,
    response: Mapping[str, object],
    *,
    model_name: str,
    duration_ms: float,
    sent_estimated_tokens: int | None = None,
) -> None:
    """Record token usage and finish reason for a non-streaming response.

    Symmetric to the streaming path (``finalize_stream`` → ``record_usage``).
    Without this, non-streaming calls (orchestrators, summarizers, context
    compressors, ``llm_query``, ...) silently bypass the request-scoped
    ``TokenTracker`` and vanish from usage/cost reporting.
    """
    from myrm_agent_harness.utils.token_economics.tracker import record_finish_reason

    choices = response.get("choices")
    first_choice = choices[0] if isinstance(choices, Sequence) and choices else None
    finish_reason = str(first_choice.get("finish_reason") or "") if isinstance(first_choice, Mapping) else ""

    if finish_reason:
        record_finish_reason(finish_reason)

    raw_usage = response.get("usage")
    record_usage(
        owner,
        raw_usage,
        model_name=model_name,
        duration_ms=duration_ms,
        finish_reason=finish_reason,
        sent_estimated_tokens=sent_estimated_tokens if raw_usage is not None else None,
    )
