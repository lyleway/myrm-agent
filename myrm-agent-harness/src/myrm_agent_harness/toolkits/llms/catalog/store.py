"""Model catalog store: immutable bundled & hot-reloaded snapshots and provider-strict lookup.

[INPUT]
- data/model_catalog.json (POS: trimmed snapshot of the community model price and context-window table)
- core.config.provider_routing::catalog_provider_matches_owner (POS: canonical provider family equivalence)
- catalog.models_dev_overlay::merge_models_dev_overlay (POS: additive overlay merge preserving LiteLLM prices & wire flags)

[OUTPUT]
- ModelInfo / CatalogSnapshot / CatalogSwapSummary: immutable snapshot & swap reporting types
- model_info / model_facts / known_models / is_deprecated / strip_openrouter_routing_variant: zero-network lookup API
- get_catalog_snapshot / catalog_generation / replace_catalog_snapshot / apply_catalog_overlay / rollback_catalog_snapshot
  / reset_catalog_snapshot / overlay_snapshot_entries / temporary_catalog_entries: atomic snapshot lifecycle API

[POS]
Single source of model facts (context window, output ceiling, prices, capability flags) for cost accounting,
budget clamps, native-search detection, and model listings. Hot-path lookups are strictly zero-network (`allow_network=False`)
and read an immutable snapshot swapped atomically under an ``RLock`` (never starting background threads on import).
"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Final

from myrm_agent_harness.core.config.provider_routing import catalog_provider_matches_owner
from myrm_agent_harness.toolkits.llms.catalog.models_dev_overlay import merge_models_dev_overlay

ModelInfo = Mapping[str, object]

_SNAPSHOT_PATH: Final[Path] = Path(__file__).parent / "data" / "model_catalog.json"
# OpenRouter routing modifiers that share the base model's window & modalities.
# `:free` is deliberately excluded because OpenRouter documents it as a distinct catalog variant.
_OPENROUTER_ROUTING_VARIANTS: Final[tuple[str, ...]] = (":nitro", ":floor", ":exacto", ":online")


@dataclass(frozen=True, slots=True)
class CatalogSnapshot:
    """Immutable point-in-time view of the model catalog and its case-folded index."""

    entries: Mapping[str, ModelInfo]
    by_lower: Mapping[str, str]
    generation: int
    source: str


@dataclass(frozen=True, slots=True)
class CatalogSwapSummary:
    """Diff summary emitted whenever the active catalog snapshot is atomically replaced."""

    generation: int
    added: int
    updated: int
    removed: int
    total: int
    source: str


_STATE_LOCK: Final[threading.RLock] = threading.RLock()
_BUNDLED_ENTRIES: Mapping[str, ModelInfo] | None = None
_BUNDLED_BY_LOWER: Mapping[str, str] | None = None
_CURRENT: CatalogSnapshot | None = None
_PREVIOUS: CatalogSnapshot | None = None
_NEXT_GENERATION: int = 1


def _build_by_lower(entries: Mapping[str, ModelInfo]) -> dict[str, str]:
    by_lower: dict[str, str] = {}
    for key in sorted(entries):
        by_lower.setdefault(key.lower(), key)
    return by_lower


def _build_snapshot(entries: Mapping[str, ModelInfo], *, generation: int, source: str) -> CatalogSnapshot:
    copied: dict[str, ModelInfo] = {str(k): dict(v) for k, v in entries.items()}
    return CatalogSnapshot(entries=copied, by_lower=_build_by_lower(copied), generation=generation, source=source)


def _load_bundled_entries() -> Mapping[str, ModelInfo]:
    global _BUNDLED_ENTRIES, _BUNDLED_BY_LOWER
    if _BUNDLED_ENTRIES is not None:
        return _BUNDLED_ENTRIES
    with _SNAPSHOT_PATH.open(encoding="utf-8") as handle:
        raw: object = json.load(handle)
    if not isinstance(raw, dict):
        raise ValueError(f"Bundled model catalog is not a JSON object: {_SNAPSHOT_PATH}")
    loaded: dict[str, ModelInfo] = {str(k): dict(v) for k, v in raw.items() if isinstance(v, Mapping)}
    _BUNDLED_ENTRIES = loaded
    _BUNDLED_BY_LOWER = _build_by_lower(loaded)
    return _BUNDLED_ENTRIES


def _bundled_snapshot(generation: int) -> CatalogSnapshot:
    bundled = _load_bundled_entries()
    by_lower = _BUNDLED_BY_LOWER if _BUNDLED_BY_LOWER is not None else _build_by_lower(bundled)
    return CatalogSnapshot(entries=bundled, by_lower=by_lower, generation=generation, source="bundled")


def get_catalog_snapshot() -> CatalogSnapshot:
    """Return the active immutable catalog snapshot (lazy-loads bundled data on first use; zero network)."""
    global _CURRENT, _NEXT_GENERATION
    snap = _CURRENT
    if snap is not None:
        return snap
    with _STATE_LOCK:
        if _CURRENT is None:
            _CURRENT = _bundled_snapshot(_NEXT_GENERATION)
            _NEXT_GENERATION += 1
        return _CURRENT


def catalog_generation() -> int:
    """Monotonic generation counter incremented on every atomic catalog swap."""
    return get_catalog_snapshot().generation


def _snapshot() -> Mapping[str, ModelInfo]:
    return get_catalog_snapshot().entries


def known_models() -> dict[str, ModelInfo]:
    """Shallow dict copy of every entry in the active catalog snapshot."""
    return dict(get_catalog_snapshot().entries)


def _snapshot_lookup(snap: CatalogSnapshot, key: str) -> ModelInfo | None:
    if (exact := snap.entries.get(key)) is not None:
        return exact
    spelled = snap.by_lower.get(key.lower())
    return snap.entries[spelled] if spelled is not None else None


def _entry(key: str) -> ModelInfo | None:
    return _snapshot_lookup(get_catalog_snapshot(), key)


def _validate_entries(entries: Mapping[str, ModelInfo], *, min_entries: int) -> None:
    if not isinstance(entries, Mapping) or len(entries) < min_entries:
        raise ValueError(f"Catalog snapshot rejected: expected at least {min_entries} entries, got {len(entries) if isinstance(entries, Mapping) else 0}")
    for key, val in entries.items():
        if not isinstance(key, str) or not key.strip() or not isinstance(val, Mapping):
            raise ValueError(f"Catalog snapshot rejected: malformed entry for key {key!r}")


def _diff_counts(old_entries: Mapping[str, ModelInfo], new_entries: Mapping[str, ModelInfo]) -> tuple[int, int, int]:
    old_keys = set(old_entries)
    new_keys = set(new_entries)
    added = len(new_keys - old_keys)
    removed = len(old_keys - new_keys)
    updated = sum(1 for key in (old_keys & new_keys) if old_entries[key] != new_entries[key])
    return added, updated, removed


def replace_catalog_snapshot(
    entries: Mapping[str, ModelInfo],
    *,
    source: str = "runtime_overlay",
    min_entries: int = 1,
) -> CatalogSwapSummary:
    """Validate and atomically swap the active immutable catalog snapshot."""
    global _CURRENT, _PREVIOUS, _NEXT_GENERATION
    _validate_entries(entries, min_entries=min_entries)
    # Build the immutable snapshot outside the lock so concurrent readers never stall.
    with _STATE_LOCK:
        prev = get_catalog_snapshot()
        generation = _NEXT_GENERATION
        _NEXT_GENERATION += 1
    next_snap = _build_snapshot(entries, generation=generation, source=source)
    with _STATE_LOCK:
        prev = _CURRENT or prev
        added, updated, removed = _diff_counts(prev.entries, next_snap.entries)
        _PREVIOUS = prev
        _CURRENT = next_snap
    return CatalogSwapSummary(
        generation=next_snap.generation,
        added=added,
        updated=updated,
        removed=removed,
        total=len(next_snap.entries),
        source=source,
    )


def apply_catalog_overlay(
    overlay: Mapping[str, ModelInfo],
    *,
    source: str = "runtime_overlay",
) -> CatalogSwapSummary:
    """Merge an additive overlay onto the bundled LiteLLM baseline and atomically swap the active snapshot."""
    bundled = _load_bundled_entries()
    merged = merge_models_dev_overlay(bundled, overlay)
    return replace_catalog_snapshot(merged, source=source, min_entries=len(bundled))


def rollback_catalog_snapshot() -> CatalogSwapSummary | None:
    """Restore the immediately preceding valid catalog snapshot, or return None if none exists."""
    with _STATE_LOCK:
        global _CURRENT, _PREVIOUS, _NEXT_GENERATION
        if _PREVIOUS is None or _CURRENT is None:
            return None
        current = _CURRENT
        restored_entries = _PREVIOUS.entries
        restored_source = _PREVIOUS.source
        generation = _NEXT_GENERATION
        _NEXT_GENERATION += 1
        restored = _build_snapshot(restored_entries, generation=generation, source=restored_source)
        added, updated, removed = _diff_counts(current.entries, restored.entries)
        _PREVIOUS = current
        _CURRENT = restored
        return CatalogSwapSummary(
            generation=restored.generation,
            added=added,
            updated=updated,
            removed=removed,
            total=len(restored.entries),
            source=restored.source,
        )


def reset_catalog_snapshot() -> None:
    """Reset the active snapshot back to the bundled baseline (clears previous rollback slot)."""
    with _STATE_LOCK:
        global _CURRENT, _PREVIOUS, _NEXT_GENERATION
        _PREVIOUS = None
        _CURRENT = _bundled_snapshot(_NEXT_GENERATION)
        _NEXT_GENERATION += 1


def _is_price(field: str) -> bool:
    return "_cost" in field or field == "tiered_pricing"


def overlay_snapshot_entries(
    base: Mapping[str, ModelInfo],
    overlays: Mapping[str, ModelInfo],
) -> dict[str, ModelInfo]:
    """Return a new mapping with ``overlays`` layered on ``base`` (stated prices replace the whole price group)."""
    base_snap = _build_snapshot(base, generation=0, source="overlay_base")
    merged: dict[str, ModelInfo] = {k: dict(v) for k, v in base.items()}
    for model, info in overlays.items():
        if not model:
            continue
        existing = dict(_resolve(model, None, lambda k, s=base_snap: _snapshot_lookup(s, k)) or {})
        if any(map(_is_price, info)):
            existing = {field: value for field, value in existing.items() if not _is_price(field)}
        merged[model] = {**existing, **dict(info)}
    return merged


@contextmanager
def temporary_catalog_entries(
    entries: Mapping[str, ModelInfo],
    *,
    replace: bool = False,
) -> Iterator[CatalogSnapshot]:
    """Scoped test helper: overlay (or replace when ``replace=True``) the active snapshot and restore on exit."""
    with _STATE_LOCK:
        global _CURRENT, _PREVIOUS, _NEXT_GENERATION
        saved_current = get_catalog_snapshot()
        saved_previous = _PREVIOUS
        next_entries = entries if replace else overlay_snapshot_entries(saved_current.entries, entries)
        scoped = _build_snapshot(next_entries, generation=_NEXT_GENERATION, source="test")
        _NEXT_GENERATION += 1
        _CURRENT = scoped
    try:
        yield scoped
    finally:
        with _STATE_LOCK:
            _CURRENT = saved_current
            _PREVIOUS = saved_previous


def strip_openrouter_routing_variant(model: str, provider: str | None = None) -> str:
    """Strip OpenRouter routing modifiers (``:nitro``/``:floor``/``:exacto``/``:online``) for lookup only.

    Never strips ``:free``, ``-preview``, ``-latest``, dates, or ``:extended``, and never applies
    outside OpenRouter.
    """
    cleaned = model.strip()
    if not cleaned:
        return cleaned
    lowered = cleaned.lower()
    is_openrouter = (provider or "").strip().lower() == "openrouter" or lowered.startswith("openrouter/")
    if not is_openrouter:
        return cleaned
    for suffix in _OPENROUTER_ROUTING_VARIANTS:
        if lowered.endswith(suffix) and len(cleaned) > len(suffix):
            return cleaned[: -len(suffix)]
    return cleaned


def _resolve(model: str, provider: str | None, entry: Callable[[str], ModelInfo | None]) -> ModelInfo | None:
    segment, sep, bare = model.partition("/")
    owner = (segment if sep else (provider or "")).strip().lower() or None
    bare = bare if sep else model
    # When both an explicit provider hint and a leading segment are present and disagree, do not cross owners.
    if sep and provider is not None:
        hint = provider.strip().lower()
        if hint and not catalog_provider_matches_owner(segment, hint):
            qualified_exact = entry(f"{hint}/{model}")
            if qualified_exact is not None:
                return qualified_exact
            exact = entry(model)
            if exact is not None and catalog_provider_matches_owner(str(exact.get("provider", "")), hint):
                return exact
            return None
    if not sep and owner is not None:
        if (qualified := entry(f"{owner}/{bare}")) is not None:
            return qualified
        unqualified = entry(bare)
        if unqualified is not None and catalog_provider_matches_owner(str(unqualified.get("provider", "")), owner):
            return unqualified
        return None
    if (exact := entry(model)) is not None:
        return exact
    if owner is None:
        return entry(bare)
    if (qualified := entry(f"{owner}/{bare}")) is not None:
        return qualified
    unqualified = entry(bare)
    if unqualified is not None and catalog_provider_matches_owner(str(unqualified.get("provider", "")), owner):
        return unqualified
    return None


def model_info(model: str, provider: str | None = None) -> ModelInfo | None:
    """The catalog entry for ``model`` (``provider/id`` or a bare id); ``provider`` is the owner hint for a bare id."""
    if not model:
        return None
    snap = get_catalog_snapshot()

    def lookup(key: str) -> ModelInfo | None:
        return _snapshot_lookup(snap, key)

    if (hit := _resolve(model, provider, lookup)) is not None:
        return hit
    normalized = strip_openrouter_routing_variant(model, provider)
    if normalized != model:
        return _resolve(normalized, provider, lookup)
    return None


def model_facts(model: str, provider: str | None = None) -> ModelInfo | None:
    """``model_info``, then (only when ``provider`` is omitted) the model behind a gateway route.

    When an explicit ``provider`` hint is given, cross-provider prefix stripping is strictly forbidden so
    caller-scoped queries (e.g. ``model_facts("fake/gpt-4o", "bedrock_converse")``) never leak another
    provider's entry.
    """
    if (info := model_info(model, provider)) is not None:
        return info
    if provider is not None:
        return None
    normalized = strip_openrouter_routing_variant(model, None)
    segments = normalized.split("/")
    for start in range(1, len(segments)):
        if (info := model_info("/".join(segments[start:]))) is not None:
            return info
    return None


def is_deprecated(info: ModelInfo, *, today: date | None = None) -> bool:
    """True once the entry's ``deprecation_date`` (``YYYY-MM-DD``) has come or ``status == 'deprecated'``."""
    status = info.get("status")
    if isinstance(status, str) and status.strip().lower() == "deprecated":
        return True
    stated = info.get("deprecation_date")
    if not isinstance(stated, str):
        return False
    try:
        return date.fromisoformat(stated) <= (today or date.today())
    except ValueError:
        return False
