"""[INPUT]
- .common (POS: shared primitives)

[OUTPUT]
- _resolve_model_max_input_tokens, _lookup_custom_model_info, _resolve_supports_vision_from_catalog, enrich_model_capabilities, enrich_model_context_window

[POS]
Model resolver: context-window and capability enrichment from custom model info / the model catalog.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from myrm_agent_harness.api.config import ModelIdentity
from myrm_agent_harness.toolkits.llms.catalog import model_facts

if TYPE_CHECKING:
    from app.core.types import ModelConfig


logger = logging.getLogger(__name__)


def _resolve_model_max_input_tokens(
    model: str,
    providers_dict: dict[str, object] | None,
    *,
    identity: ModelIdentity | None = None,
) -> int | None:
    """Query the true max_input_tokens for a model.

    Priority: exact customModelInfo (by provider_id/raw_model) > the model catalog.
    Returns None if the model is unknown (caller falls back to 128K).
    """
    custom = _lookup_custom_model_info(model, providers_dict, identity=identity)
    if custom is not None:
        val = custom.get("max_input_tokens")
        if isinstance(val, (int, float)) and not isinstance(val, bool) and val > 0:
            return int(val)

    catalog_key = identity.qualified_id if identity is not None else model
    window = (model_facts(catalog_key) or {}).get("max_input_tokens")
    return window if isinstance(window, int) and not isinstance(window, bool) and window > 0 else None


def _lookup_custom_model_info(
    model: str,
    providers_dict: dict[str, object] | None,
    *,
    identity: ModelIdentity | None = None,
) -> dict[str, object] | None:
    """Return customModelInfo entry for a model by exact ``provider_id/raw_model`` key.

    Never scans across unrelated providers by bare model name.
    """
    if not providers_dict or not isinstance(providers_dict, dict):
        return None
    custom_info = providers_dict.get("customModelInfo")
    if not isinstance(custom_info, dict):
        return None

    lookup_key = identity.qualified_id if identity is not None else model
    direct = custom_info.get(lookup_key)
    if isinstance(direct, dict):
        return direct

    if identity is None and "/" not in model:
        qualified_openai = custom_info.get(f"openai/{model}")
        if isinstance(qualified_openai, dict):
            return qualified_openai
    return None


def _resolve_supports_vision_from_catalog(model: str) -> bool | None:
    vision = (model_facts(model) or {}).get("supports_vision")
    return vision if isinstance(vision, bool) else None


def enrich_model_capabilities(
    cfg: "ModelConfig",
    providers_dict: dict[str, object] | None,
    *,
    selection_supports_vision: bool | None = None,
) -> "ModelConfig":
    """Enrich supports_vision from frontend selection, exact customModelInfo, or the model catalog."""
    if selection_supports_vision is not None:
        return cfg.model_copy(update={"supports_vision": selection_supports_vision})

    custom = _lookup_custom_model_info(cfg.model, providers_dict, identity=cfg.model_identity)
    if custom is not None and isinstance(custom.get("supports_vision"), bool):
        return cfg.model_copy(update={"supports_vision": custom["supports_vision"]})

    catalog_key = cfg.model_identity.qualified_id if cfg.model_identity is not None else cfg.model
    catalog_vision = _resolve_supports_vision_from_catalog(catalog_key)
    if catalog_vision is not None:
        return cfg.model_copy(update={"supports_vision": catalog_vision})

    return cfg


def enrich_model_context_window(
    cfg: "ModelConfig",
    providers_dict: dict[str, object] | None,
) -> "ModelConfig":
    """Enrich a ModelConfig with the model's true max_context_tokens.

    If max_context_tokens is already set, returns the config unchanged.
    Otherwise queries exact customModelInfo / the model catalog for the model's real
    max_input_tokens and returns a new ModelConfig with it set.
    """
    if cfg.max_context_tokens is not None:
        return cfg

    max_input = _resolve_model_max_input_tokens(cfg.model, providers_dict, identity=cfg.model_identity)
    if max_input is not None:
        return cfg.model_copy(update={"max_context_tokens": max_input})

    return cfg
