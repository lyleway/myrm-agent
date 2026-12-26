"""Model introspection utilities.

[INPUT]
- langchain_core.language_models.BaseChatModel (POS: LangChain LLM base class)
- toolkits.llms.catalog::model_facts (POS: context window and output ceiling per model, also behind a gateway route)

[OUTPUT]
- WrapsChatModels: the mixin of a chat model that serves requests through other chat models
- get_model_context_limit(): best-effort extraction of model context window size
- get_model_output_ceiling(): documented per-response output ceiling of a model, or None when unmapped
- clamp_budget_to_model_ceiling(): limit an upward output-budget adjustment to the known ceiling

[POS]
Stateless utilities for inspecting LLM model properties.
"""

from __future__ import annotations

from abc import ABC, abstractmethod

from langchain_core.language_models import BaseChatModel

from myrm_agent_harness.core.config.model_identity import ResolvedModelMetadata
from myrm_agent_harness.toolkits.llms.catalog import model_facts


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


def get_model_context_limit(llm: BaseChatModel) -> int | None:
    """Best-effort extraction of the model's context window size.

    Returns None if the limit cannot be determined (graceful — skip the check).
    Only checks attributes that represent the input context window,
    never output-limit attributes like ``max_tokens``.

    A wrapper (``WrapsChatModels``) answers with the smallest window of the models behind it that state one: a
    request may be served by any of them, so a larger window of another must not be assumed.
    """
    if isinstance(llm, WrapsChatModels):
        windows = [window for window in map(get_model_context_limit, llm.wrapped_models()) if window is not None]
        return min(windows) if windows else None

    resolved_meta = getattr(llm, "resolved_metadata", None)
    if isinstance(resolved_meta, ResolvedModelMetadata):
        bound_window = _positive_int(resolved_meta.max_context_tokens)
        if bound_window is not None:
            return bound_window

    for attr in ("n_ctx", "model_max_context_length", "max_input_tokens"):
        val = getattr(llm, attr, None)
        if isinstance(val, int) and val > 0:
            return val

    # Check extra_body options num_ctx (Ollama / Local endpoints)
    extra_body = getattr(llm, "extra_body", None)
    if isinstance(extra_body, dict):
        options = extra_body.get("options")
        if isinstance(options, dict):
            num_ctx = options.get("num_ctx")
            if isinstance(num_ctx, int) and num_ctx > 0:
                return num_ctx

    if isinstance(resolved_meta, ResolvedModelMetadata) and resolved_meta.identity is not None:
        return _positive_int((model_facts(resolved_meta.identity.qualified_id) or {}).get("max_input_tokens"))

    model_name = getattr(llm, "model_name", "") or getattr(llm, "model", "") or ""
    # Chat-model objects are duck-typed here: a wrapper that exposes no usable name is "unknown", not an error.
    if not isinstance(model_name, str) or not model_name:
        return None

    return _positive_int((model_facts(model_name) or {}).get("max_input_tokens"))


def get_model_output_ceiling(model_name: str) -> int | None:
    """Documented per-response output ceiling of *model_name*, or None when the catalog does not know it.

    Only ``max_output_tokens`` is trusted: for part of the catalog the legacy ``max_tokens``
    field holds the context window, which would turn a budget clamp into a no-op.
    """
    if not model_name:
        return None
    return _positive_int((model_facts(model_name) or {}).get("max_output_tokens"))


def clamp_budget_to_model_ceiling(model_name: str, requested: int, *, accepted: int) -> int:
    """Limit an upward output-budget adjustment to the model's known ceiling.

    ``accepted`` is a budget the provider already served: the caller's configured cap, or the
    base budget of a call that just truncated. A table ceiling below it is a stale entry rather
    than a limit, so the result never drops below ``accepted``; an unknown ceiling leaves
    ``requested`` untouched.
    """
    ceiling = get_model_output_ceiling(model_name)
    if ceiling is None:
        return requested
    return max(accepted, min(requested, ceiling))
