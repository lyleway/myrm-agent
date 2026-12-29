"""Isolated catalog inference restricted strictly to recognized built-in cloud providers.

[INPUT]
- catalog.store::_snapshot, is_deprecated, model_info, strip_openrouter_routing_variant (POS: bundled catalog snapshot)
- core.config.model_identity::ResolvedContextWindow (POS: three-state context window value object)

[OUTPUT]
- BUILTIN_CLOUD_PROVIDERS: recognized built-in cloud providers eligible for isolated inference
- InferredCatalogFacts: inferred window and unanimous safe capability flags (never prices or transport flags)
- is_builtin_cloud_provider: admission predicate (rejects local providers and unmapped custom endpoints)
- infer_builtin_cloud_facts: isolated lower_median window and unanimous capability inference
- resolve_catalog_window: unified three-state catalog window lookup (declared / catalog_inferred / unknown)

[POS]
Strictly isolated fallback for recognized built-in cloud providers whose catalog coverage has gaps.
Never consulted by billing (`cost_per_token`, `cost_engine`) or wire transport capability checks
(`transport/bedrock_*`, `transport/capabilities`). Local providers (`ollama`, `lm_studio`) and
arbitrary unmapped custom endpoints are unconditionally refused and remain ``unknown``.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache
from typing import Final

from myrm_agent_harness.core.config.model_identity import ResolvedContextWindow
from myrm_agent_harness.toolkits.llms.catalog import store as _catalog_store
from myrm_agent_harness.toolkits.llms.catalog.store import (
    ModelInfo,
    _snapshot,
    is_deprecated,
    model_info,
    strip_openrouter_routing_variant,
)

# Built-in cloud providers eligible for isolated catalog_inferred fallback.
# Local providers (`ollama`, `lm_studio`) and unmapped custom endpoints are strictly excluded.
BUILTIN_CLOUD_PROVIDERS: Final[frozenset[str]] = frozenset(
    {
        "ai302",
        "anthropic",
        "azure",
        "bedrock",
        "bedrock_converse",
        "cerebras",
        "cohere",
        "cohere_chat",
        "dashscope",
        "deepinfra",
        "deepseek",
        "fireworks_ai",
        "gemini",
        "groq",
        "jina_ai",
        "minimax",
        "mistral",
        "moonshot",
        "novita",
        "nvidia",
        "openai",
        "opencode_go",
        "openrouter",
        "perplexity",
        "siliconflow",
        "spark",
        "together_ai",
        "vercel_ai_gateway",
        "vertex_ai",
        "volcengine",
        "xai",
        "xiaomi_mimo",
        "zai",
    }
)

_SAFE_BOOLEAN_CAPABILITIES: Final[tuple[str, ...]] = (
    "supports_vision",
    "supports_function_calling",
    "supports_reasoning",
    "supports_audio_input",
    "supports_video_input",
)

# Generic single-segment router aliases (e.g. `openrouter/auto` = 2M) must never be matched
# via cross-provider tail fallback.
_GENERIC_TAIL_ALIASES: Final[frozenset[str]] = frozenset(
    {"auto", "free", "default", "latest", "router", "chat", "model"}
)


@dataclass(frozen=True, slots=True)
class InferredCatalogFacts:
    """Safely inferred facts for a recognized built-in cloud provider (zero prices or wire flags)."""

    max_input_tokens: int | None = None
    supports_vision: bool | None = None
    supports_function_calling: bool | None = None
    supports_reasoning: bool | None = None
    supports_audio_input: bool | None = None
    supports_video_input: bool | None = None
    candidate_count: int = 0


def is_builtin_cloud_provider(provider_id: str | None) -> bool:
    """True only for recognized built-in cloud providers (never local or unmapped custom endpoints)."""
    return bool(provider_id and provider_id.strip().lower() in BUILTIN_CLOUD_PROVIDERS)


def _positive_int(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None


def _is_fine_tuned_key(key_lower: str) -> bool:
    return key_lower.startswith("ft:") or "/ft:" in key_lower or ":ft-" in key_lower


@lru_cache(maxsize=1)
def _active_candidate_index() -> Mapping[str, tuple[ModelInfo, ...]]:
    """Index active, non-fine-tuned snapshot entries by canonical model tails for O(1) inference."""
    buckets: dict[str, list[ModelInfo]] = {}
    for key, entry in _snapshot().items():
        key_lower = key.lower()
        if _is_fine_tuned_key(key_lower) or is_deprecated(entry):
            continue
        segments = key_lower.split("/")
        # Index full key, provider-stripped suffix, and final model tail (never stripping version/preview/free suffixes).
        indexed_keys: set[str] = {key_lower}
        if len(segments) >= 2:
            indexed_keys.add("/".join(segments[1:]))
            indexed_keys.add(segments[-1])
        for candidate_key in indexed_keys:
            if candidate_key:
                buckets.setdefault(candidate_key, []).append(entry)
    return {k: tuple(v) for k, v in buckets.items()}


def _lower_median(values: list[int]) -> int:
    ordered = sorted(values)
    return ordered[(len(ordered) - 1) // 2]


def _resolve_unanimous_bool(
    buckets: tuple[tuple[ModelInfo, ...], ...],
    field: str,
) -> bool | None:
    """Resolve a boolean capability from the most specific bucket that observes it.

    A conflicting bucket stops fallback and returns ``None`` so explicit disagreement on a
    specific ``vendor/model`` key never leaks to a less specific tail bucket.
    """
    for bucket in buckets:
        observed = [entry[field] for entry in bucket if isinstance(entry.get(field), bool)]
        if observed:
            first = bool(observed[0])
            return first if all(bool(item) is first for item in observed) else None
    return None


def _candidate_lookup_keys(model: str, provider_id: str) -> tuple[str, ...]:
    normalized = strip_openrouter_routing_variant(model, provider_id).strip()
    pid_lower = provider_id.strip().lower()
    raw = normalized
    if raw.lower().startswith(f"{pid_lower}/"):
        raw = raw[len(pid_lower) + 1 :]
    raw_lower = raw.lower()
    if not raw_lower:
        return ()
    # Never strip `-preview`, `-latest`, dates, `:extended`, or `:free`.
    if "/" in raw_lower:
        tail = raw_lower.rsplit("/", 1)[-1]
        if tail and tail not in _GENERIC_TAIL_ALIASES:
            return (raw_lower, tail)
        return (raw_lower,)
    return () if raw_lower in _GENERIC_TAIL_ALIASES else (raw_lower,)


def _registered_candidates(lookup_keys: tuple[str, ...]) -> tuple[ModelInfo, ...]:
    """Check runtime registrations (normally empty in production) matching ``lookup_keys``."""
    with _catalog_store._LOCK:
        if not _catalog_store._REGISTERED:
            return ()
        items = list(_catalog_store._REGISTERED.items())

    target_set = set(lookup_keys)
    matched: list[ModelInfo] = []
    for key, entry in items:
        key_lower = key.lower()
        if _is_fine_tuned_key(key_lower) or is_deprecated(entry):
            continue
        segments = key_lower.split("/")
        indexed = {key_lower}
        if len(segments) >= 2:
            indexed.add("/".join(segments[1:]))
            indexed.add(segments[-1])
        if indexed & target_set:
            matched.append(entry)
    return tuple(matched)


def _lookup_candidates(index: Mapping[str, tuple[ModelInfo, ...]], lookup_key: str) -> tuple[ModelInfo, ...]:
    return index.get(lookup_key) or _registered_candidates((lookup_key,))


def infer_builtin_cloud_facts(model: str, provider_id: str | None) -> InferredCatalogFacts | None:
    """Infer context window (``lower_median``) and unanimous capabilities for built-in cloud providers only.

    Returns ``None`` for local providers, unmapped custom endpoints, or when no active non-``ft:``
    catalog candidates match. Never infers prices, prompt caching, web search, or transport flags.
    """
    if not model or not is_builtin_cloud_provider(provider_id):
        return None
    assert provider_id is not None

    lookup_keys = _candidate_lookup_keys(model, provider_id)
    if not lookup_keys:
        return None
    index = _active_candidate_index()
    buckets = tuple(bucket for key in lookup_keys if (bucket := _lookup_candidates(index, key)))
    if not buckets:
        return None

    inferred_window: int | None = None
    window_candidate_count = 0
    for bucket in buckets:
        windows = [w for entry in bucket if (w := _positive_int(entry.get("max_input_tokens"))) is not None]
        if windows:
            inferred_window = _lower_median(windows)
            window_candidate_count = len(bucket)
            break

    flags = {field: _resolve_unanimous_bool(buckets, field) for field in _SAFE_BOOLEAN_CAPABILITIES}
    if inferred_window is None and all(value is None for value in flags.values()):
        return None

    return InferredCatalogFacts(
        max_input_tokens=inferred_window,
        supports_vision=flags["supports_vision"],
        supports_function_calling=flags["supports_function_calling"],
        supports_reasoning=flags["supports_reasoning"],
        supports_audio_input=flags["supports_audio_input"],
        supports_video_input=flags["supports_video_input"],
        candidate_count=window_candidate_count or len(buckets[0]),
    )


def resolve_catalog_window(model: str, provider_id: str | None = None) -> ResolvedContextWindow:
    """Resolve a model's context window from the catalog in three explicit states.

    1. Strict ``model_info`` match -> ``declared``
    2. Recognized built-in cloud provider ``infer_builtin_cloud_facts`` -> ``catalog_inferred``
    3. Otherwise (unmapped custom endpoint, local model, unknown variant) -> ``unknown`` (``tokens=None``)
    """
    if not model or not model.strip():
        return ResolvedContextWindow(tokens=None, source="unknown")

    effective_provider = provider_id.strip().lower() if provider_id and provider_id.strip() else None
    if effective_provider is None and "/" in model:
        effective_provider = model.split("/", 1)[0].strip().lower() or None

    strict = model_info(model, effective_provider)
    if strict is not None:
        strict_window = _positive_int(strict.get("max_input_tokens"))
        if strict_window is not None:
            return ResolvedContextWindow(tokens=strict_window, source="declared")

    if is_builtin_cloud_provider(effective_provider):
        inferred = infer_builtin_cloud_facts(model, effective_provider)
        if inferred is not None and inferred.max_input_tokens is not None:
            return ResolvedContextWindow(tokens=inferred.max_input_tokens, source="catalog_inferred")

    return ResolvedContextWindow(tokens=None, source="unknown")


__all__ = [
    "BUILTIN_CLOUD_PROVIDERS",
    "InferredCatalogFacts",
    "infer_builtin_cloud_facts",
    "is_builtin_cloud_provider",
    "resolve_catalog_window",
]
