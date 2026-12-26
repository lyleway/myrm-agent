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

from collections.abc import Mapping, Sequence
from typing import Protocol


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

    record_usage(
        owner,
        response.get("usage"),
        model_name=model_name,
        duration_ms=duration_ms,
        finish_reason=finish_reason,
    )
