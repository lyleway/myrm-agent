"""Agent-layer re-export of the framework provider routing & identity SSOT.

[INPUT]
- core.config.provider_routing (POS: framework-agnostic provider routing, models.dev mapping, and family identity SSOT)

[OUTPUT]
- Re-exports BUILTIN_PROVIDER_ROUTE_SEGMENT, BUILTIN_PROVIDER_MODELS_DEV_IDS, BUILTIN_PROVIDER_PRIMARY_MODELS_DEV_ID,
  CATALOG_PROVIDER_FAMILY_ALIASES, CUSTOM_COMPAT_TYPE_ROUTE_SEGMENT, canonical_catalog_provider_family,
  catalog_provider_matches_owner, known_route_segments_ordered, route_prefix_for_effective,
  normalize_env_model_selection_string

[POS]
Agent config facade preserving the public ``agent.config.provider_routing`` import surface while keeping the SSOT
in ``core.config.provider_routing`` so ``toolkits/`` never imports from ``agent/``.
"""

from __future__ import annotations

from myrm_agent_harness.core.config.provider_routing import (
    BUILTIN_PROVIDER_MODELS_DEV_IDS,
    BUILTIN_PROVIDER_PRIMARY_MODELS_DEV_ID,
    BUILTIN_PROVIDER_ROUTE_SEGMENT,
    CATALOG_PROVIDER_FAMILY_ALIASES,
    CUSTOM_COMPAT_TYPE_ROUTE_SEGMENT,
    canonical_catalog_provider_family,
    catalog_provider_matches_owner,
    known_route_segments_ordered,
    normalize_env_model_selection_string,
    route_prefix_for_effective,
)

__all__ = [
    "BUILTIN_PROVIDER_MODELS_DEV_IDS",
    "BUILTIN_PROVIDER_PRIMARY_MODELS_DEV_ID",
    "BUILTIN_PROVIDER_ROUTE_SEGMENT",
    "CATALOG_PROVIDER_FAMILY_ALIASES",
    "CUSTOM_COMPAT_TYPE_ROUTE_SEGMENT",
    "canonical_catalog_provider_family",
    "catalog_provider_matches_owner",
    "known_route_segments_ordered",
    "normalize_env_model_selection_string",
    "route_prefix_for_effective",
]
