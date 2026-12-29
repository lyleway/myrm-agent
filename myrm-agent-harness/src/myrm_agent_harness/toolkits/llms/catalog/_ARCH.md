# catalog/

## Overview

Model catalog: context windows, output ceilings, per-token prices (flat or `tiered_pricing` rows), deprecation dates, and
request-shaping capability flags per model. Hot-path lookups (`model_info`, `model_facts`, `resolve_catalog_window`,
`cost_per_token`) are strictly zero-network (`allow_network=False`) and read an immutable `CatalogSnapshot` swapped
atomically under an `RLock`. Offline `scripts/sync_model_catalog.py` merges LiteLLM and `models.dev` into
`data/model_catalog.json` + `data/models_dev_fallback.json.gz`; at runtime Server lifespan refreshes via SWR/ETag and
applies additive `models.dev` overlays onto the bundled LiteLLM baseline via `apply_catalog_overlay`.

## File Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| `__init__.py` | Package | Exports lookup API (`model_info`, `model_facts`, `known_models`, `is_deprecated`, `strip_openrouter_routing_variant`, `cost_per_token`, `supports_web_search`), isolated inference (`BUILTIN_CLOUD_PROVIDERS`, `InferredCatalogFacts`, `is_builtin_cloud_provider`, `infer_builtin_cloud_facts`, `resolve_catalog_window`), atomic snapshot API (`CatalogSnapshot`, `CatalogSwapSummary`, `get_catalog_snapshot`, `catalog_generation`, `replace_catalog_snapshot`, `apply_catalog_overlay`, `rollback_catalog_snapshot`, `reset_catalog_snapshot`, `overlay_snapshot_entries`, `temporary_catalog_entries`), and `models_dev_overlay` helpers | — |
| `store.py` | Core | Immutable `CatalogSnapshot` lifecycle (`RLock`-guarded atomic swap, rollback, reset, scoped test overlay) and provider-family-strict lookup: case-insensitive, provider-scoped (`owner/bare` wins over bare keys; bare fallback requires canonical provider-family ownership via `catalog_provider_matches_owner`); OpenRouter routing modifiers (`:nitro`/`:floor`/`:exacto`/`:online`) stripped on lookup only; `is_deprecated` checks `status == 'deprecated'` and `deprecation_date` | ✅ |
| `models_dev_overlay.py` | Core | Pure `models.dev` field projection (`project_models_dev_catalog`), canonical catalog entry conversion (`models_dev_to_catalog_entries`, strictly preferring `limit.input` over `limit.context`), non-destructive additive merge (`merge_models_dev_overlay` preserving LiteLLM prices/wire flags), and bundled offline fallback loader (`load_bundled_models_dev_fallback`) | ✅ |
| `inference.py` | Core | Generation-keyed isolated `catalog_inferred` fallback restricted strictly to `BUILTIN_CLOUD_PROVIDERS` (excludes local `ollama`/`lm_studio` and unmapped custom endpoints): walks lookup keys independently for active non-`ft:` `lower_median` window and unanimous safe boolean capabilities (avoiding null-window shadowing while blocking generic single-segment router tails like `auto`/`free`/`router`; never prices, prompt caching, web search, or transport flags); exposes three-state `resolve_catalog_window` (`declared` / `catalog_inferred` / `unknown`) | ✅ |
| `pricing.py` | Core | `cost_per_token`: cache-aware cost with `tiered_pricing` and flat `*_above_200k_tokens` rates; `None` for unpriced models | ✅ |
| `data/model_catalog.json` | Data | Bundled baseline snapshot; every entry carries its owning `provider` and integer limits | — |
| `data/models_dev_fallback.json.gz` | Data | Bundled gzipped `models.dev` projection (~320 KB) for offline cold-start fallback | — |

## Key Dependencies

- `agent.config.provider_routing` (`BUILTIN_PROVIDER_MODELS_DEV_IDS`, `catalog_provider_matches_owner`)
- Consumed by `utils/token_economics`, `toolkits/llms/core/llm.py`, `toolkits/llms/utils/model_utils.py`,
  `toolkits/llms/transport/capabilities.py`, `toolkits/llms/adapters/wire/routing.py`, and Server model/proxy APIs

## Constraints

- Prompt-size tiers bill the whole request at the tier the prompt falls in; pinned by `test_pricing_tiers.py`.
- Hot-path catalog queries never perform network I/O and never spawn background threads on import.
- Billing (`cost_engine`, `pricing.py`) and transport flags (`transport/capabilities.py`, Bedrock profiles) never read cross-provider `catalog_inferred` guesses.
- Never strip generic `-preview`, `-latest`, date stamps, `:extended`, or OpenRouter `:free` suffixes to borrow windows.
