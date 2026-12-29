"""Pure models.dev projection and additive catalog overlay transforms.

[INPUT]
- agent.config.provider_routing::BUILTIN_PROVIDER_MODELS_DEV_IDS (POS: 33-provider canonical models.dev SSOT)
- Raw models.dev API JSON dictionary (provider_id -> provider payload)

[OUTPUT]
- MODELS_DEV_FALLBACK_PATH: bundled gzipped projected models.dev fallback snapshot path
- project_models_dev_catalog: trim raw models.dev JSON to fields read by frontend settings
- models_dev_to_catalog_entries: convert models.dev entries into canonical Harness catalog entries
- merge_models_dev_overlay: add new models and fill missing non-wire/non-price metadata onto a LiteLLM baseline
- load_bundled_models_dev_fallback: load decompressed bundled fallback JSON bytes when offline

[POS]
Shared pure transformation layer used by offline `scripts/sync_model_catalog.py` and Server runtime SWR refresh so
offline builds and runtime hot-reloads obey identical provider mapping, `limit.input` vs `limit.context` isolation,
and LiteLLM pricing/wire-flag precedence.
"""

from __future__ import annotations

import gzip
import math
from collections.abc import Mapping
from pathlib import Path
from typing import Final

from myrm_agent_harness.agent.config.provider_routing import BUILTIN_PROVIDER_MODELS_DEV_IDS

MODELS_DEV_FALLBACK_PATH: Final[Path] = Path(__file__).parent / "data" / "models_dev_fallback.json.gz"

_PROJECTED_MODEL_FIELDS: Final[tuple[str, ...]] = (
    "release_date",
    "status",
    "tool_call",
    "reasoning",
    "attachment",
    "modalities",
    "cost",
    "limit",
)

# Fields models.dev may backfill on an existing LiteLLM entry when absent (never overwrites LiteLLM prices/wire flags).
_BACKFILL_FIELDS: Final[tuple[str, ...]] = (
    "max_input_tokens",
    "max_output_tokens",
    "supports_vision",
    "supports_function_calling",
    "supports_reasoning",
    "supports_audio_input",
    "supports_video_input",
    "supports_pdf_input",
    "release_date",
    "status",
)

_PRICE_KEYS: Final[tuple[str, ...]] = (
    "input_cost_per_token",
    "output_cost_per_token",
    "cache_read_input_token_cost",
    "cache_creation_input_token_cost",
    "tiered_pricing",
)


def _positive_int(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    if isinstance(value, float) and math.isfinite(value) and value > 0:
        return int(value)
    return None


def _per_token_rate(per_million: object) -> float | None:
    if isinstance(per_million, bool) or not isinstance(per_million, (int, float)):
        return None
    val = float(per_million)
    if not math.isfinite(val) or val < 0:
        return None
    return val / 1_000_000.0


def _input_modalities(raw_model: Mapping[str, object]) -> set[str]:
    modalities = raw_model.get("modalities")
    items: object = modalities.get("input") if isinstance(modalities, Mapping) else modalities
    if not isinstance(items, list):
        return set()
    return {str(token).strip().lower() for token in items if isinstance(token, str) and token.strip()}


def project_models_dev_catalog(raw: Mapping[str, object]) -> dict[str, dict[str, object]]:
    """Trim raw models.dev payload (~7.5 MB) to the exact provider/model fields consumed by frontend settings."""
    projected: dict[str, dict[str, object]] = {}
    for provider_id, raw_provider in raw.items():
        if not isinstance(provider_id, str) or not isinstance(raw_provider, Mapping):
            continue
        raw_models = raw_provider.get("models")
        if not isinstance(raw_models, Mapping):
            continue
        models_out: dict[str, dict[str, object]] = {}
        for model_id, raw_model in raw_models.items():
            if not isinstance(model_id, str) or not isinstance(raw_model, Mapping):
                continue
            item: dict[str, object] = {
                "id": str(raw_model.get("id") or model_id),
                "name": str(raw_model.get("name") or model_id),
            }
            for field in _PROJECTED_MODEL_FIELDS:
                val = raw_model.get(field)
                if val is not None:
                    item[field] = val
            models_out[model_id] = item
        provider_entry: dict[str, object] = {
            "id": str(raw_provider.get("id") or provider_id),
            "name": str(raw_provider.get("name") or provider_id),
            "models": models_out,
        }
        api_url = raw_provider.get("api")
        if isinstance(api_url, str) and api_url.strip():
            provider_entry["api"] = api_url.strip()
        projected[provider_id] = provider_entry
    return projected


def _convert_model_entry(app_provider: str, raw_model: Mapping[str, object]) -> dict[str, object]:
    entry: dict[str, object] = {"provider": app_provider, "mode": "chat"}

    limit = raw_model.get("limit")
    if isinstance(limit, Mapping):
        # Strictly prefer `limit.input` over `limit.context` so models where input < total context are never inflated.
        input_limit = _positive_int(limit.get("input"))
        context_limit = _positive_int(limit.get("context"))
        effective_input = input_limit if input_limit is not None else context_limit
        if effective_input is not None:
            entry["max_input_tokens"] = effective_input
        output_limit = _positive_int(limit.get("output"))
        if output_limit is not None:
            entry["max_output_tokens"] = output_limit

    cost = raw_model.get("cost")
    if isinstance(cost, Mapping):
        if (inp := _per_token_rate(cost.get("input"))) is not None:
            entry["input_cost_per_token"] = inp
        if (out := _per_token_rate(cost.get("output"))) is not None:
            entry["output_cost_per_token"] = out
        if (cache_read := _per_token_rate(cost.get("cache_read"))) is not None:
            entry["cache_read_input_token_cost"] = cache_read
        if (cache_write := _per_token_rate(cost.get("cache_write"))) is not None:
            entry["cache_creation_input_token_cost"] = cache_write

    input_mods = _input_modalities(raw_model)
    if input_mods:
        entry["supports_vision"] = "image" in input_mods
        if "audio" in input_mods:
            entry["supports_audio_input"] = True
        if "video" in input_mods:
            entry["supports_video_input"] = True
        if "pdf" in input_mods:
            entry["supports_pdf_input"] = True

    if isinstance(raw_model.get("tool_call"), bool):
        entry["supports_function_calling"] = bool(raw_model["tool_call"])
    if isinstance(raw_model.get("reasoning"), bool):
        entry["supports_reasoning"] = bool(raw_model["reasoning"])

    release_date = raw_model.get("release_date")
    if isinstance(release_date, str) and release_date.strip():
        entry["release_date"] = release_date.strip()
    status = raw_model.get("status")
    if isinstance(status, str) and status.strip():
        entry["status"] = status.strip().lower()

    return entry


def models_dev_to_catalog_entries(raw: Mapping[str, object]) -> dict[str, dict[str, object]]:
    """Build canonical ``<app_provider>/<model_id>`` catalog entries from raw models.dev data."""
    entries: dict[str, dict[str, object]] = {}
    for app_provider, md_provider_ids in BUILTIN_PROVIDER_MODELS_DEV_IDS.items():
        # Iterate secondary -> primary so primary provider id wins any model-id collision.
        for md_provider_id in reversed(md_provider_ids):
            raw_provider = raw.get(md_provider_id)
            if not isinstance(raw_provider, Mapping):
                continue
            raw_models = raw_provider.get("models")
            if not isinstance(raw_models, Mapping):
                continue
            for model_id, raw_model in raw_models.items():
                if not isinstance(model_id, str) or not model_id.strip() or not isinstance(raw_model, Mapping):
                    continue
                canonical_id = model_id.strip()
                key = canonical_id if canonical_id.lower().startswith(f"{app_provider}/") else f"{app_provider}/{canonical_id}"
                entries[key] = _convert_model_entry(app_provider, raw_model)
    return entries


def merge_models_dev_overlay(
    base: Mapping[str, Mapping[str, object]],
    overlay: Mapping[str, Mapping[str, object]],
) -> dict[str, dict[str, object]]:
    """Overlay models.dev entries onto a LiteLLM catalog baseline without clobbering authoritative LiteLLM facts."""
    merged: dict[str, dict[str, object]] = {key: dict(val) for key, val in base.items()}
    lower_to_key: dict[str, str] = {}
    for key in sorted(merged):
        lower_to_key.setdefault(key.lower(), key)

    for key, ov_entry in overlay.items():
        existing_key = key if key in merged else lower_to_key.get(key.lower())
        if existing_key is None:
            merged[key] = dict(ov_entry)
            lower_to_key[key.lower()] = key
            continue
        existing = merged[existing_key]
        for field in _BACKFILL_FIELDS:
            if field not in existing and field in ov_entry:
                existing[field] = ov_entry[field]
        # Only backfill flat prices when the LiteLLM entry states no pricing at all.
        if not any(pk in existing for pk in _PRICE_KEYS):
            for pk in _PRICE_KEYS:
                if pk in ov_entry:
                    existing[pk] = ov_entry[pk]
    return merged


def load_bundled_models_dev_fallback() -> bytes | None:
    """Return decompressed UTF-8 JSON bytes of the bundled models.dev fallback projection, or None when absent."""
    if not MODELS_DEV_FALLBACK_PATH.is_file():
        return None
    try:
        return gzip.decompress(MODELS_DEV_FALLBACK_PATH.read_bytes())
    except OSError:
        return None


__all__ = [
    "MODELS_DEV_FALLBACK_PATH",
    "load_bundled_models_dev_fallback",
    "merge_models_dev_overlay",
    "models_dev_to_catalog_entries",
    "project_models_dev_catalog",
]
