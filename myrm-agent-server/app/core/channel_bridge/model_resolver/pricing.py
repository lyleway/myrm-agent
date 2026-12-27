"""[INPUT]
- .layering::lookup_layered_model_info (POS: physically separated user/discovered/legacy model metadata lookup)
- myrm_agent_harness.api.config::ModelIdentity, ModelPricing (POS: immutable identity & per-call pricing)
- myrm_agent_harness.toolkits.llms.catalog::cost_per_token (POS: strict catalog pricing check)

[OUTPUT]
- resolve_custom_model_pricing: resolve call-scoped ModelPricing without mutating global catalog tables
- enrich_model_pricing: return a ModelConfig with call-scoped ModelPricing attached when applicable

[POS]
Model resolver: stateless call-scoped pricing resolution. Keeps user pricing isolated per provider/config
and protects built-in catalog tiered/cache pricing from being overwritten by auto-imported flat rates.
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

from myrm_agent_harness.api.config import ModelIdentity, ModelPricing
from myrm_agent_harness.toolkits.llms.catalog import cost_per_token

from .layering import lookup_layered_model_info

if TYPE_CHECKING:
    from app.core.types import ModelConfig


def _optional_non_negative_number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    coerced = float(value)
    if not math.isfinite(coerced) or coerced < 0.0:
        return None
    return 0.0 if coerced == 0.0 else coerced


def resolve_custom_model_pricing(
    model: str,
    providers_dict: dict[str, object] | None,
    *,
    identity: ModelIdentity | None = None,
) -> ModelPricing | None:
    """Resolve call-scoped per-token pricing for one model without mutating the global catalog.

    - Supports explicit ``$0/$0`` free rates (e.g. self-hosted or ``:free`` models).
    - Auto-imported ``source == 'api'`` flat rates never override an existing strict catalog price
      (preserving built-in ``tiered_pricing`` and cache read/write rates).
    """
    layers = lookup_layered_model_info(model, providers_dict, identity=identity)
    info = layers.user_override or layers.legacy_api
    if info is None:
        return None

    input_per_m = _optional_non_negative_number(info.get("input_cost_per_million"))
    output_per_m = _optional_non_negative_number(info.get("output_cost_per_million"))
    if input_per_m is None or output_per_m is None:
        return None

    # Auto-imported flat prices must not clobber richer catalog pricing (tiered_pricing, cache rates).
    if info.get("source") == "api":
        catalog_key = identity.qualified_id if identity is not None else model
        provider_hint = identity.provider_id if identity is not None and identity.provider_id else None
        if cost_per_token(catalog_key, 1, 1, provider=provider_hint) is not None:
            return None

    cache_read_raw = info.get("cache_read_cost_per_million")
    if cache_read_raw is None:
        cache_read_raw = info.get("cache_cost_per_million")
    cache_read_per_m = _optional_non_negative_number(cache_read_raw)
    cache_write_per_m = _optional_non_negative_number(info.get("cache_write_cost_per_million"))

    return ModelPricing.from_per_million(
        input_per_m,
        output_per_m,
        cache_read_per_million=cache_read_per_m,
        cache_write_per_million=cache_write_per_m,
    )


def enrich_model_pricing(
    cfg: "ModelConfig",
    providers_dict: dict[str, object] | None,
) -> "ModelConfig":
    """Attach call-scoped custom pricing to ``cfg`` when unset."""
    if getattr(cfg, "model_pricing", None) is not None:
        return cfg

    model_name = getattr(cfg, "model", None)
    if not isinstance(model_name, str) or not model_name:
        return cfg

    identity_raw = getattr(cfg, "model_identity", None)
    identity = identity_raw if isinstance(identity_raw, ModelIdentity) else None
    pricing = resolve_custom_model_pricing(model_name, providers_dict, identity=identity)
    if pricing is None or not hasattr(cfg, "model_copy"):
        return cfg
    return cfg.model_copy(update={"model_pricing": pricing})
