"""Run-scoped, route-specific context window clamping after provider overflow errors.

[INPUT]
- core.config.model_identity::DEFAULT_MAX_CONTEXT_TOKENS / ResolvedModelMetadata (POS: fallback context window SSOT and immutable model metadata)
- toolkits.llms.errors.output_limit::parse_context_window_limit (POS: pure parser for explicit provider-stated total context windows)
- toolkits.llms.utils.model_utils::WrapsChatModels / get_model_context_limit (POS: stateless model context window introspection)

[OUTPUT]
- RUNTIME_CLAMPED_WINDOWS_KEY: merged_context key storing per-route clamped windows for the active run
- MAX_OVERFLOW_RETRIES: shared bounded retry ceiling for overflow and long-context-tier recovery
- resolve_llm_route_key(): canonical route identity isolating clamps per active model/endpoint
- get_runtime_clamped_window(): read active run's clamped window for one route
- apply_runtime_window_clamp(): apply downward-only clamp to a candidate context window
- record_runtime_clamped_window(): parse provider error and store strictly smaller run-scoped clamp

[POS]
Shared foundation helper in ``agent.context_management.infra`` so streaming overflow recovery,
the pre-send pressure gate, the context pipeline middleware, and SummarizeProcessor all read the
same run-scoped clamp without mutating shared LLM instances or persisting across sessions.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING

from langchain_core.runnables import RunnableBinding

from myrm_agent_harness.core.config.model_identity import (
    DEFAULT_MAX_CONTEXT_TOKENS,
    ResolvedModelMetadata,
)
from myrm_agent_harness.toolkits.llms.errors.output_limit import parse_context_window_limit
from myrm_agent_harness.toolkits.llms.utils.model_utils import (
    WrapsChatModels,
    get_model_context_limit,
)

if TYPE_CHECKING:
    from langchain_core.language_models import BaseChatModel

RUNTIME_CLAMPED_WINDOWS_KEY = "_runtime_clamped_context_windows"
MAX_OVERFLOW_RETRIES = 2

_DEFAULT_ROUTE_KEY = "__default_route__"


def _positive_int(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None


def _unwrap_primary_leaf(llm: BaseChatModel) -> BaseChatModel:
    """Inspect the active leaf behind WrapsChatModels / RunnableBinding without mutating anything."""
    seen: set[int] = set()
    current: BaseChatModel = llm
    for _ in range(8):
        if id(current) in seen:
            break
        seen.add(id(current))
        if isinstance(current, RunnableBinding):
            current = current.bound  # type: ignore[assignment]
            continue
        try:
            raw_dict = vars(current)
        except TypeError:
            raw_dict = {}
        if "bound" in raw_dict and raw_dict["bound"] is not None and raw_dict["bound"] is not current:
            current = raw_dict["bound"]
            continue
        if not isinstance(current, WrapsChatModels):
            break
        active_fn = getattr(current, "active_wrapped_model", None)
        if callable(active_fn):
            try:
                active = active_fn()
            except Exception:
                active = None
            if active is not None and active is not current:
                current = active
                continue
        wrapped = current.wrapped_models()
        if not wrapped:
            break
        current = wrapped[0]
    return current


def _fallback_route_fields(fallback_ctx: object) -> tuple[str, str]:
    """Best-effort (endpoint_or_provider, model) from StreamContext-like objects."""
    if fallback_ctx is None:
        return "", ""
    llm_info = getattr(fallback_ctx, "llm_info", None)
    merged = getattr(fallback_ctx, "merged_context", None)

    model = ""
    endpoint = ""
    for source in (llm_info, merged):
        if not isinstance(source, Mapping):
            continue
        if not model:
            raw_model = source.get("model_name") or source.get("model")
            if isinstance(raw_model, str) and raw_model.strip():
                model = raw_model.strip()
        if not endpoint:
            raw_ep = source.get("api_base") or source.get("base_url") or source.get("provider_id")
            if isinstance(raw_ep, str) and raw_ep.strip():
                endpoint = raw_ep.strip()
    return endpoint, model


def resolve_llm_route_key(
    llm: BaseChatModel | None,
    *,
    fallback_ctx: object = None,
) -> str:
    """Compute a normalized route key for the active model/endpoint.

    Isolates run-scoped clamps so failing over to a different fallback model or
    running a separate auxiliary summarizer never inherits the failed route's cap.
    """
    provider_or_base = ""
    model_id = ""

    if llm is not None:
        leaf = _unwrap_primary_leaf(llm)
        resolved_meta = getattr(leaf, "resolved_metadata", None)
        if isinstance(resolved_meta, ResolvedModelMetadata) and resolved_meta.identity is not None:
            provider_or_base = resolved_meta.identity.provider_id.strip()
            model_id = resolved_meta.identity.raw_model.strip() or resolved_meta.identity.qualified_id.strip()

        if not provider_or_base:
            for attr in ("api_base", "base_url", "openai_api_base"):
                raw_base = getattr(leaf, attr, None)
                if isinstance(raw_base, str) and raw_base.strip():
                    provider_or_base = raw_base.strip().rstrip("/")
                    break

        if not model_id:
            for attr in ("model_name", "model"):
                raw_model = getattr(leaf, attr, None)
                if isinstance(raw_model, str) and raw_model.strip():
                    model_id = raw_model.strip()
                    break

    if not provider_or_base or not model_id:
        fb_ep, fb_model = _fallback_route_fields(fallback_ctx)
        if not provider_or_base:
            provider_or_base = fb_ep.rstrip("/")
        if not model_id:
            model_id = fb_model

    if not provider_or_base and not model_id:
        return _DEFAULT_ROUTE_KEY
    return f"{provider_or_base.lower()}|{model_id.lower()}"


def get_runtime_clamped_window(
    merged_context: Mapping[str, object] | None,
    llm: BaseChatModel | None,
    *,
    fallback_ctx: object = None,
) -> int | None:
    """Return the active run's clamped context window for *llm*'s route, or None."""
    if not isinstance(merged_context, Mapping):
        return None
    clamps = merged_context.get(RUNTIME_CLAMPED_WINDOWS_KEY)
    if not isinstance(clamps, Mapping):
        return None
    route_key = resolve_llm_route_key(llm, fallback_ctx=fallback_ctx)
    return _positive_int(clamps.get(route_key))


def apply_runtime_window_clamp(
    window: int,
    merged_context: Mapping[str, object] | None,
    llm: BaseChatModel | None,
    *,
    fallback_ctx: object = None,
) -> int:
    """Apply any strictly smaller run-scoped clamp for *llm*'s route to *window*."""
    clamped = get_runtime_clamped_window(merged_context, llm, fallback_ctx=fallback_ctx)
    if clamped is not None and clamped < window:
        return clamped
    return window


def _resolve_current_effective_window(
    merged_context: Mapping[str, object] | None,
    llm: BaseChatModel | None,
    *,
    current_effective_window: int | None,
    fallback_ctx: object,
) -> int:
    if (explicit := _positive_int(current_effective_window)) is not None:
        return apply_runtime_window_clamp(explicit, merged_context, llm, fallback_ctx=fallback_ctx)

    base: int | None = None
    if llm is not None:
        try:
            base = _positive_int(get_model_context_limit(llm))
        except Exception:
            base = None
    if base is None and isinstance(merged_context, Mapping):
        base = _positive_int(merged_context.get("max_context_tokens"))
    effective = base if base is not None else DEFAULT_MAX_CONTEXT_TOKENS
    return apply_runtime_window_clamp(effective, merged_context, llm, fallback_ctx=fallback_ctx)


def record_runtime_clamped_window(
    merged_context: dict[str, object] | None,
    llm: BaseChatModel | None,
    exc: Exception,
    *,
    current_effective_window: int | None = None,
    fallback_ctx: object = None,
) -> int | None:
    """Record a strictly smaller deployment context window in the run's merged_context.

    Never mutates shared LLM instances and never persists beyond ``merged_context``.
    Returns the clamped token count when a stricter cap was recorded, else None.
    """
    if not isinstance(merged_context, dict):
        return None
    parsed = parse_context_window_limit(exc)
    if parsed is None:
        return None

    current = _resolve_current_effective_window(
        merged_context,
        llm,
        current_effective_window=current_effective_window,
        fallback_ctx=fallback_ctx,
    )
    if parsed >= current:
        return None

    route_key = resolve_llm_route_key(llm, fallback_ctx=fallback_ctx)
    existing = merged_context.get(RUNTIME_CLAMPED_WINDOWS_KEY)
    updated: dict[str, int] = {}
    if isinstance(existing, Mapping):
        for key, value in existing.items():
            if isinstance(key, str) and (valid := _positive_int(value)) is not None:
                updated[key] = valid
    updated[route_key] = parsed
    merged_context[RUNTIME_CLAMPED_WINDOWS_KEY] = updated
    return parsed


__all__ = [
    "MAX_OVERFLOW_RETRIES",
    "RUNTIME_CLAMPED_WINDOWS_KEY",
    "apply_runtime_window_clamp",
    "get_runtime_clamped_window",
    "record_runtime_clamped_window",
    "resolve_llm_route_key",
]
