"""Model catalog: context windows, output ceilings, prices and capability flags per model.

[INPUT]
- catalog.store (POS: immutable bundled & hot-reloaded snapshots, provider-strict lookup)
- catalog.pricing (POS: cache-aware token pricing)
- catalog.models_dev_overlay (POS: pure models.dev projection and additive overlay transforms)

[OUTPUT]
- ModelInfo / CatalogSnapshot / CatalogSwapSummary / model_info / model_facts / known_models / is_deprecated
- apply_catalog_overlay / catalog_generation / get_catalog_snapshot / replace_catalog_snapshot / rollback_catalog_snapshot
  / reset_catalog_snapshot / temporary_catalog_entries
- cost_per_token: USD cost of one call's token counts
- supports_web_search: whether the model offers a provider-native search tool

[POS]
The single price and capability table of the harness. Hot-path lookups are zero-network and read an
atomically swapped immutable snapshot; Server lifespan refreshes the snapshot from models.dev via SWR.
"""

from myrm_agent_harness.toolkits.llms.catalog.inference import (
    BUILTIN_CLOUD_PROVIDERS,
    InferredCatalogFacts,
    infer_builtin_cloud_facts,
    is_builtin_cloud_provider,
    resolve_catalog_window,
)
from myrm_agent_harness.toolkits.llms.catalog.models_dev_overlay import (
    MODELS_DEV_FALLBACK_PATH,
    load_bundled_models_dev_fallback,
    merge_models_dev_overlay,
    models_dev_to_catalog_entries,
    project_models_dev_catalog,
)
from myrm_agent_harness.toolkits.llms.catalog.pricing import cost_per_token
from myrm_agent_harness.toolkits.llms.catalog.store import (
    CatalogSnapshot,
    CatalogSwapSummary,
    ModelInfo,
    apply_catalog_overlay,
    catalog_generation,
    get_catalog_snapshot,
    is_deprecated,
    known_models,
    model_facts,
    model_info,
    overlay_snapshot_entries,
    replace_catalog_snapshot,
    reset_catalog_snapshot,
    rollback_catalog_snapshot,
    strip_openrouter_routing_variant,
    temporary_catalog_entries,
)


def supports_web_search(model: str, provider: str | None = None) -> bool:
    info = model_info(model, provider)
    return bool(info and info.get("supports_web_search") is True)


__all__ = [
    "BUILTIN_CLOUD_PROVIDERS",
    "MODELS_DEV_FALLBACK_PATH",
    "CatalogSnapshot",
    "CatalogSwapSummary",
    "InferredCatalogFacts",
    "ModelInfo",
    "apply_catalog_overlay",
    "catalog_generation",
    "cost_per_token",
    "get_catalog_snapshot",
    "infer_builtin_cloud_facts",
    "is_builtin_cloud_provider",
    "is_deprecated",
    "known_models",
    "load_bundled_models_dev_fallback",
    "merge_models_dev_overlay",
    "model_facts",
    "model_info",
    "models_dev_to_catalog_entries",
    "overlay_snapshot_entries",
    "project_models_dev_catalog",
    "replace_catalog_snapshot",
    "reset_catalog_snapshot",
    "rollback_catalog_snapshot",
    "resolve_catalog_window",
    "strip_openrouter_routing_variant",
    "supports_web_search",
    "temporary_catalog_entries",
]
