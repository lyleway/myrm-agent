"""[INPUT]
- .layering::lookup_layered_model_info (POS: physically separated user/discovered/legacy model metadata lookup)
- myrm_agent_harness.api.config::ModelIdentity, ResolvedContextWindow (POS: canonical identity & three-state window)
- myrm_agent_harness.toolkits.llms.catalog::infer_builtin_cloud_facts, is_builtin_cloud_provider, model_info, resolve_catalog_window (POS: strict catalog & isolated built-in cloud inference)

[OUTPUT]
- resolve_model_context_window, _resolve_model_max_input_tokens, _lookup_custom_model_info, _resolve_supports_vision_from_catalog, enrich_model_capabilities, enrich_model_context_window

[POS]
Model resolver: three-state context-window and capability enrichment from layered user overrides,
endpoint observations bound to normalized base URL, strict catalog entries, and isolated built-in cloud inference.
"""

from __future__ import annotations

import logging
import threading
from typing import TYPE_CHECKING

from myrm_agent_harness.api.config import ModelIdentity, ResolvedContextWindow
from myrm_agent_harness.toolkits.llms.catalog import (
    catalog_generation,
    infer_builtin_cloud_facts,
    is_builtin_cloud_provider,
    model_info,
    resolve_catalog_window,
)

from .layering import lookup_layered_model_info

if TYPE_CHECKING:
    from app.core.types import ModelConfig


logger = logging.getLogger(__name__)

_FALLBACK_WARN_LOCK = threading.Lock()
_FALLBACK_WARN_GENERATION = -1
_FALLBACK_WARNED_ROUTES: set[tuple[str | None, str]] = set()
_MAX_FALLBACK_WARNED_ROUTES = 4096


def _should_log_default_fallback(provider_hint: str | None, model: str) -> bool:
    """Emit at most one ``source=default_fallback`` warning per ``(provider_hint, model)`` per catalog generation."""
    global _FALLBACK_WARN_GENERATION
    generation = catalog_generation()
    route = (provider_hint, model)
    with _FALLBACK_WARN_LOCK:
        if generation != _FALLBACK_WARN_GENERATION:
            _FALLBACK_WARNED_ROUTES.clear()
            _FALLBACK_WARN_GENERATION = generation
        if route in _FALLBACK_WARNED_ROUTES:
            return False
        if len(_FALLBACK_WARNED_ROUTES) >= _MAX_FALLBACK_WARNED_ROUTES:
            _FALLBACK_WARNED_ROUTES.clear()
        _FALLBACK_WARNED_ROUTES.add(route)
        return True


def _catalog_query_parts(
    model: str,
    identity: ModelIdentity | None,
) -> tuple[str, str | None]:
    catalog_key = identity.qualified_id if identity is not None else model
    if identity is not None and identity.provider_id:
        return catalog_key, identity.provider_id
    if "/" in catalog_key:
        provider_segment = catalog_key.split("/", 1)[0].strip()
        return catalog_key, provider_segment or None
    return catalog_key, None


def resolve_model_context_window(
    model: str,
    providers_dict: dict[str, object] | None,
    *,
    identity: ModelIdentity | None = None,
    base_url: str | None = None,
) -> ResolvedContextWindow:
    """Resolve a model's context window with explicit provenance (``declared`` / ``catalog_inferred`` / ``unknown``).

    Priority:
    1. Explicit user override (capped by confirmed endpoint hard limit) or endpoint observation -> ``declared``
    2. Strict catalog entry -> ``declared``
    3. Recognized built-in cloud provider isolated inference -> ``catalog_inferred``
    4. Non-empty historical ``source=='api'`` record (weak fallback) -> ``declared``
    5. Unknown (never guesses for local or unmapped custom endpoints) -> ``unknown``
    """
    layers = lookup_layered_model_info(
        model,
        providers_dict,
        identity=identity,
        base_url=base_url,
    )
    local_window = layers.effective_window()
    if local_window is not None:
        return ResolvedContextWindow(tokens=local_window, source="declared")

    catalog_key, provider_hint = _catalog_query_parts(model, identity)
    catalog_resolved = resolve_catalog_window(catalog_key, provider_id=provider_hint)
    if catalog_resolved.tokens is not None:
        return catalog_resolved

    legacy_window = layers.legacy_api_window()
    if legacy_window is not None:
        return ResolvedContextWindow(tokens=legacy_window, source="declared")

    return ResolvedContextWindow(tokens=None, source="unknown")


def _resolve_model_max_input_tokens(
    model: str,
    providers_dict: dict[str, object] | None,
    *,
    identity: ModelIdentity | None = None,
    base_url: str | None = None,
) -> int | None:
    """Query the resolved max_input_tokens for a model (returns None when unknown)."""
    return resolve_model_context_window(
        model,
        providers_dict,
        identity=identity,
        base_url=base_url,
    ).tokens


def _lookup_custom_model_info(
    model: str,
    providers_dict: dict[str, object] | None,
    *,
    identity: ModelIdentity | None = None,
) -> dict[str, object] | None:
    """Return non-empty customModelInfo entry by exact ``provider_id/raw_model`` key.

    Ignores legacy all-false ``source=='api'`` empty shells and never scans across unrelated providers.
    """
    layers = lookup_layered_model_info(model, providers_dict, identity=identity)
    return layers.user_override or layers.legacy_api


def _resolve_supports_vision_from_catalog(
    model: str,
    *,
    provider_id: str | None = None,
) -> bool | None:
    effective_provider = provider_id
    if effective_provider is None and "/" in model:
        effective_provider = model.split("/", 1)[0].strip() or None
    strict = model_info(model, effective_provider)
    if strict is not None and isinstance(strict.get("supports_vision"), bool):
        return bool(strict["supports_vision"])
    inferred = infer_builtin_cloud_facts(model, effective_provider)
    if inferred is not None and inferred.supports_vision is not None:
        return inferred.supports_vision
    return None


def enrich_model_capabilities(
    cfg: "ModelConfig",
    providers_dict: dict[str, object] | None,
    *,
    selection_supports_vision: bool | None = None,
) -> "ModelConfig":
    """Enrich supports_vision from explicit selection, layered user/discovered info, catalog, or non-empty legacy api."""
    if selection_supports_vision is not None:
        return cfg.model_copy(update={"supports_vision": selection_supports_vision})

    layers = lookup_layered_model_info(
        cfg.model,
        providers_dict,
        identity=cfg.model_identity,
        base_url=cfg.base_url,
    )
    local_vision = layers.effective_boolean("supports_vision")
    if local_vision is not None:
        return cfg.model_copy(update={"supports_vision": local_vision})

    catalog_key, provider_hint = _catalog_query_parts(cfg.model, cfg.model_identity)
    catalog_vision = _resolve_supports_vision_from_catalog(catalog_key, provider_id=provider_hint)
    if catalog_vision is not None:
        return cfg.model_copy(update={"supports_vision": catalog_vision})

    legacy_vision = layers.legacy_api_boolean("supports_vision")
    if legacy_vision is not None:
        return cfg.model_copy(update={"supports_vision": legacy_vision})

    return cfg


def resolve_model_max_output_tokens(
    model: str,
    providers_dict: dict[str, object] | None,
    *,
    identity: ModelIdentity | None = None,
    base_url: str | None = None,
) -> int | None:
    """Resolve a user or endpoint-observed max_output_tokens override (None when unset)."""
    layers = lookup_layered_model_info(
        model,
        providers_dict,
        identity=identity,
        base_url=base_url,
    )
    local_out = layers.effective_max_output_tokens()
    if local_out is not None:
        return local_out
    return layers.legacy_api_max_output_tokens()


def enrich_model_context_window(
    cfg: "ModelConfig",
    providers_dict: dict[str, object] | None,
) -> "ModelConfig":
    """Enrich a ModelConfig with resolved max_context_tokens, window_source, and max_output_tokens.

    If max_context_tokens is already set, still fills max_output_tokens when missing and overridden.
    """
    updates: dict[str, object] = {}
    if cfg.max_output_tokens is None:
        resolved_out = resolve_model_max_output_tokens(
            cfg.model,
            providers_dict,
            identity=cfg.model_identity,
            base_url=cfg.base_url,
        )
        if resolved_out is not None:
            updates["max_output_tokens"] = resolved_out

    if cfg.max_context_tokens is not None:
        return cfg.model_copy(update=updates) if updates else cfg

    resolved = resolve_model_context_window(
        cfg.model,
        providers_dict,
        identity=cfg.model_identity,
        base_url=cfg.base_url,
    )
    if resolved.tokens is not None:
        updates["max_context_tokens"] = resolved.tokens
        updates["window_source"] = resolved.source
        return cfg.model_copy(update=updates)

    if cfg.window_source == "unknown":
        return cfg.model_copy(update=updates) if updates else cfg

    _, provider_hint = _catalog_query_parts(cfg.model, cfg.model_identity)
    if is_builtin_cloud_provider(provider_hint) and _should_log_default_fallback(provider_hint, cfg.model):
        logger.warning(
            "Context window unresolved for built-in cloud model=%s (provider=%s); "
            "downstream will fall back to default_max_context_tokens (source=default_fallback)",
            cfg.model,
            provider_hint,
        )
    updates["window_source"] = "unknown"
    return cfg.model_copy(update=updates)
