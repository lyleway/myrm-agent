"""Provider routing table and HTTP selection normalization (single source of truth).

[INPUT]
- (none) Pure data + string transforms.

[OUTPUT]
- BUILTIN_PROVIDER_ROUTE_SEGMENT: settings UI provider id -> route first path segment
- BUILTIN_PROVIDER_MODELS_DEV_IDS: built-in cloud provider id -> ordered models.dev provider ids
- BUILTIN_PROVIDER_PRIMARY_MODELS_DEV_ID: built-in cloud provider id -> primary models.dev provider id
- CATALOG_PROVIDER_FAMILY_ALIASES: LiteLLM sub-provider aliases -> canonical catalog owner family
- canonical_catalog_provider_family / catalog_provider_matches_owner: family-aware ownership check
- CUSTOM_COMPAT_TYPE_ROUTE_SEGMENT: custom compat type id -> route first path segment
- route_prefix_for_effective: provider or provider_type -> prefix ending with ``/``
- normalize_env_model_selection_string: env/model-picker style string -> route model id
- known_route_segments_ordered: unique segments, longest first (UI + codegen)

[POS]
Framework-agnostic routing & provider identity authority shared across ``toolkits/``, ``agent/``,
catalog sync, server tests, and generated frontend constants without introducing layer coupling.
"""

from __future__ import annotations

from typing import Final

BUILTIN_PROVIDER_ROUTE_SEGMENT: dict[str, str] = {
    "openai": "openai",
    "anthropic": "anthropic",
    "gemini": "gemini",
    "deepseek": "deepseek",
    "openrouter": "openrouter",
    "zai": "zai",
    "xai": "xai",
    "ollama": "ollama",
    "moonshot": "moonshot",
    "lm_studio": "lm_studio",
    "mistral": "mistral",
    "together_ai": "together_ai",
    "siliconflow": "openai",
    "volcengine": "volcengine",
    "fireworks_ai": "fireworks_ai",
    "minimax": "minimax",
    "groq": "groq",
    "dashscope": "dashscope",
    "azure": "azure",
    "spark": "openai",
    "perplexity": "perplexity",
    "cohere_chat": "cohere_chat",
    "bedrock": "bedrock",
    "cerebras": "cerebras",
    "xiaomi_mimo": "xiaomi_mimo",
    "nvidia": "openai",
    "ai302": "openai",
    "opencode_go": "openai",
    "vercel_ai_gateway": "openai",
}

CUSTOM_COMPAT_TYPE_ROUTE_SEGMENT: dict[str, str] = {
    "openai-like": "openai",
    "gemini-like": "gemini",
    "anthropic-like": "anthropic",
}

_OPENAI_ROUTE_FAMILY: frozenset[str] = frozenset(
    {
        "openai",
        "siliconflow",
        "spark",
        "openai_compatible",
        "openai_like",
        "ai302",
        "opencode_go",
        "vercel_ai_gateway",
        "nvidia",
    }
)

_GEMINI_ROUTE_FAMILY: frozenset[str] = frozenset(
    {
        "gemini_compatible",
        "gemini_like",
    }
)

_ANTHROPIC_ROUTE_FAMILY: frozenset[str] = frozenset(
    {
        "anthropic_compatible",
        "anthropic_like",
    }
)

# First path segment in BASIC_MODEL / modelSelection (hyphen-normalized) -> route segment
_HTTP_SELECTION_FIRST_SEGMENT: dict[str, str] = {
    "openai-like": "openai",
    "openai-compatible": "openai",
    "siliconflow": "openai",
    "opencode-go": "openai",
    "gemini-like": "gemini",
    "anthropic-like": "anthropic",
    "xiaomi": "xiaomi_mimo",
    "xiaomi_mimo": "xiaomi_mimo",
}


def route_prefix_for_effective(effective: str) -> str:
    """Return the route prefix (always ends with ``/``) for a provider or provider_type string."""
    key = effective.replace("-", "_").lower()
    if key == "openai":
        return "openai/"
    if key in _OPENAI_ROUTE_FAMILY:
        return "openai/"
    if key in _GEMINI_ROUTE_FAMILY:
        return "gemini/"
    if key in _ANTHROPIC_ROUTE_FAMILY:
        return "anthropic/"
    if key == "minimax":
        return "minimax/"
    if key == "xiaomi_mimo":
        return "xiaomi_mimo/"
    return f"{effective}/"


def normalize_env_model_selection_string(model: str) -> str:
    """Rewrite the first path segment to a route segment when it is a known alias.

    Used for HTTP ``modelSelection.model`` strings and test env ``BASIC_MODEL`` / ``LITE_MODEL``.
    """
    s = model.strip()
    if "/" not in s:
        return s
    left, right = s.split("/", 1)
    key = left.lower().replace("_", "-")
    route = _HTTP_SELECTION_FIRST_SEGMENT.get(key)
    if route:
        return f"{route}/{right}"
    return s


# Single source of truth mapping every built-in cloud provider to its ordered models.dev provider ids.
# Empty tuple marks providers explicitly audited as absent from models.dev (never silently unmapped).
BUILTIN_PROVIDER_MODELS_DEV_IDS: Final[dict[str, tuple[str, ...]]] = {
    "ai302": ("302ai",),
    "anthropic": ("anthropic",),
    "azure": ("azure",),
    "bedrock": ("amazon-bedrock",),
    "bedrock_converse": ("amazon-bedrock",),
    "cerebras": ("cerebras",),
    "cohere": ("cohere",),
    "cohere_chat": ("cohere",),
    "dashscope": ("alibaba-cn", "alibaba"),
    "deepinfra": ("deepinfra",),
    "deepseek": ("deepseek",),
    "fireworks_ai": ("fireworks-ai",),
    "gemini": ("google",),
    "groq": ("groq",),
    "jina_ai": (),
    "minimax": ("minimax-coding-plan", "minimax"),
    "mistral": ("mistral",),
    "moonshot": ("moonshotai-cn", "moonshotai"),
    "novita": ("novita-ai",),
    "nvidia": ("nvidia",),
    "openai": ("openai",),
    "opencode_go": ("opencode-go",),
    "openrouter": ("openrouter",),
    "perplexity": ("perplexity",),
    "siliconflow": ("siliconflow-cn", "siliconflow"),
    "spark": (),
    "together_ai": ("togetherai",),
    "vercel_ai_gateway": ("vercel",),
    "vertex_ai": ("google-vertex", "google-vertex-anthropic"),
    "volcengine": ("volcengine",),
    "xai": ("xai",),
    "xiaomi_mimo": ("xiaomi",),
    "zai": ("zai",),
}

BUILTIN_PROVIDER_PRIMARY_MODELS_DEV_ID: Final[dict[str, str]] = {
    provider_id: ids[0] for provider_id, ids in BUILTIN_PROVIDER_MODELS_DEV_IDS.items() if ids
}

# LiteLLM sub-provider tags that belong to the same canonical catalog owner family.
# Strictly never merges distinct clouds (e.g. `gemini` and `vertex_ai` remain separate families).
CATALOG_PROVIDER_FAMILY_ALIASES: Final[dict[str, str]] = {
    "bedrock_converse": "bedrock",
    "cohere_chat": "cohere",
    "text-completion-openai": "openai",
}


def canonical_catalog_provider_family(provider: str) -> str:
    """Normalize a catalog entry's ``provider`` tag or owner hint into its canonical family."""
    cleaned = provider.strip().lower()
    if not cleaned:
        return ""
    if cleaned.startswith("vertex_ai-"):
        return "vertex_ai"
    return CATALOG_PROVIDER_FAMILY_ALIASES.get(cleaned, cleaned)


def catalog_provider_matches_owner(entry_provider: str, owner: str) -> bool:
    """True when a bare catalog entry's ``provider`` tag belongs to the requested ``owner`` family."""
    entry_family = canonical_catalog_provider_family(entry_provider)
    owner_family = canonical_catalog_provider_family(owner)
    return bool(entry_family and owner_family and entry_family == owner_family)


def known_route_segments_ordered() -> tuple[str, ...]:
    """Distinct route segments, longest-first then lexicographic (stable tie-break)."""
    segments: set[str] = set(BUILTIN_PROVIDER_ROUTE_SEGMENT.values())
    segments.update(CUSTOM_COMPAT_TYPE_ROUTE_SEGMENT.values())
    return tuple(sorted(segments, key=lambda x: (-len(x), x)))


__all__ = [
    "BUILTIN_PROVIDER_MODELS_DEV_IDS",
    "BUILTIN_PROVIDER_PRIMARY_MODELS_DEV_ID",
    "BUILTIN_PROVIDER_ROUTE_SEGMENT",
    "CATALOG_PROVIDER_FAMILY_ALIASES",
    "CUSTOM_COMPAT_TYPE_ROUTE_SEGMENT",
    "canonical_catalog_provider_family",
    "catalog_provider_matches_owner",
    "known_route_segments_ordered",
    "route_prefix_for_effective",
    "normalize_env_model_selection_string",
]
