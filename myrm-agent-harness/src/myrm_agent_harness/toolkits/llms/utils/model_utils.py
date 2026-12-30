"""Model introspection utilities.

[INPUT]
- langchain_core.language_models.BaseChatModel (POS: LangChain LLM base class)
- toolkits.llms.catalog::model_facts (POS: context window and output ceiling per model, also behind a gateway route)

[OUTPUT]
- WrapsChatModels: the mixin of a chat model that serves requests through other chat models
- resolve_model_context_window(): three-state (declared / catalog_inferred / unknown) model context window lookup
- get_model_context_limit(): best-effort extraction of model context window size
- get_model_output_ceiling(): documented per-response output ceiling of a model, or None when unmapped
- clamp_budget_to_model_ceiling(): limit an upward output-budget adjustment to the known ceiling

[POS]
Stateless utilities for inspecting LLM model properties.
"""

from __future__ import annotations

from abc import ABC, abstractmethod

from langchain_core.language_models import BaseChatModel

from myrm_agent_harness.core.config.model_identity import ResolvedContextWindow, ResolvedModelMetadata
from myrm_agent_harness.toolkits.llms.catalog import model_facts, resolve_catalog_window


def _positive_int(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None


class WrapsChatModels(ABC):
    """A chat model that serves its requests through other chat models.

    The window such a wrapper can promise is the one of the models behind it, so ``get_model_context_limit`` asks
    them instead of reading the wrapper, which carries no model of its own.
    """

    @abstractmethod
    def wrapped_models(self) -> tuple[BaseChatModel, ...]:
        """The models that serve this wrapper's requests; the ones it only falls back to are left out."""


def resolve_model_context_window(llm: BaseChatModel) -> ResolvedContextWindow:
    """Resolve a chat model's context window with explicit provenance (``declared`` / ``catalog_inferred`` / ``unknown``).

    A wrapper (``WrapsChatModels``) answers with the smallest known window among its wrapped leaves,
    preserving provenance (``catalog_inferred`` if the limiting leaf is inferred, otherwise ``declared``).
    """
    if isinstance(llm, WrapsChatModels):
        resolved = [
            item
            for item in map(resolve_model_context_window, llm.wrapped_models())
            if item.tokens is not None
        ]
        if not resolved:
            return ResolvedContextWindow(tokens=None, source="unknown")
        smallest = min(resolved, key=lambda item: item.tokens or 0)
        return smallest

    resolved_meta = getattr(llm, "resolved_metadata", None)
    if isinstance(resolved_meta, ResolvedModelMetadata):
        bound_window = _positive_int(resolved_meta.max_context_tokens)
        if bound_window is not None:
            source = resolved_meta.window_source if resolved_meta.window_source != "unknown" else "declared"
            return ResolvedContextWindow(tokens=bound_window, source=source)

    for attr in ("n_ctx", "model_max_context_length", "max_input_tokens"):
        val = getattr(llm, attr, None)
        if isinstance(val, int) and not isinstance(val, bool) and val > 0:
            return ResolvedContextWindow(tokens=val, source="declared")

    extra_body = getattr(llm, "extra_body", None)
    if isinstance(extra_body, dict):
        options = extra_body.get("options")
        if isinstance(options, dict):
            num_ctx = options.get("num_ctx")
            if isinstance(num_ctx, int) and not isinstance(num_ctx, bool) and num_ctx > 0:
                return ResolvedContextWindow(tokens=num_ctx, source="declared")

    if isinstance(resolved_meta, ResolvedModelMetadata) and resolved_meta.identity is not None:
        return resolve_catalog_window(
            resolved_meta.identity.qualified_id,
            resolved_meta.identity.provider_id or None,
        )

    model_name = getattr(llm, "model_name", "") or getattr(llm, "model", "") or ""
    if not isinstance(model_name, str) or not model_name:
        return ResolvedContextWindow(tokens=None, source="unknown")

    return resolve_catalog_window(model_name)


def get_model_context_limit(llm: BaseChatModel) -> int | None:
    """Best-effort extraction of the model's context window size.

    Returns None if the limit cannot be determined (graceful — skip the check).
    Only checks attributes that represent the input context window,
    never output-limit attributes like ``max_tokens``.

    A wrapper (``WrapsChatModels``) answers with the smallest window of the models behind it that state one: a
    request may be served by any of them, so a larger window of another must not be assumed.
    """
    return resolve_model_context_window(llm).tokens


def get_model_output_ceiling(model_name: str, provider: str | None = None) -> int | None:
    """Documented per-response output ceiling of *model_name*, or None when the catalog does not know it.

    Only ``max_output_tokens`` is trusted: for part of the catalog the legacy ``max_tokens``
    field holds the context window, which would turn a budget clamp into a no-op.
    """
    if not model_name:
        return None
    return _positive_int((model_facts(model_name, provider) or {}).get("max_output_tokens"))


def clamp_budget_to_model_ceiling(
    model_name: str,
    requested: int,
    *,
    accepted: int,
    override_ceiling: int | None = None,
    provider: str | None = None,
) -> int:
    """Limit an upward output-budget adjustment to the model's known ceiling.

    When ``override_ceiling`` is a positive int (user or endpoint override on ``ResolvedModelMetadata``),
    it always takes precedence over static catalog lookups.

    ``accepted`` is a budget the provider already served: the caller's configured cap, or the
    base budget of a call that just truncated. A ceiling below it is never used to shrink below
    ``accepted``; an unknown ceiling leaves ``requested`` untouched.
    """
    explicit = _positive_int(override_ceiling)
    if explicit is not None:
        ceiling: int | None = explicit
    elif provider is not None:
        ceiling = get_model_output_ceiling(model_name, provider)
    else:
        ceiling = get_model_output_ceiling(model_name)
    if ceiling is None:
        return requested
    return max(accepted, min(requested, ceiling))
