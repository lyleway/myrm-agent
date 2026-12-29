"""Immutable model identity, call-scoped pricing, and resolved metadata value objects.

[INPUT]
- (none — pure stdlib dataclasses and validation)

[OUTPUT]
- WindowSource: three-state context window provenance literal (declared / catalog_inferred / unknown)
- ModelIdentity: immutable canonical (provider_id, raw_model) independent of wire route rewriting
- ModelPricing: immutable call-scoped per-token USD pricing overrides
- ResolvedModelMetadata: immutable snapshot bound to leaf LLM instances and cache keys

[POS]
Framework-agnostic model identity SSOT under core/config/. Decouples canonical provider/model
identity, resolved context window, and per-call pricing from wire routing prefixes so catalog
lookup, usage accounting, and cache isolation stay exact without mutating global tables or
leaking internal metadata into outbound wire payloads.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Final, Literal

WindowSource = Literal["declared", "catalog_inferred", "unknown"]

DEFAULT_MAX_CONTEXT_TOKENS: Final[int] = 128_000

_OPENROUTER_PROVIDER_ID = "openrouter"


def _normalize_raw_model(provider_id: str, raw_model: str) -> str:
    """Fold only exact redundant leading ``provider_id/`` gateway prefixes.

    Preserves nested organization namespaces (e.g. ``Qwen/Qwen3.8-2.4T-A95B``,
    ``anthropic/claude-opus-4.6`` under ``vercel_ai_gateway``) and OpenRouter's
    two-segment ``openrouter/*`` model slugs (e.g. ``openrouter/auto``) while
    folding redundant route prefixes such as ``openrouter/openai/gpt-5.4`` or
    ``openrouter/openrouter/auto``.
    """
    cleaned = raw_model.strip()
    pid = provider_id.strip()
    if not pid or "/" not in cleaned:
        return cleaned

    pid_lower = pid.lower()
    if pid_lower == _OPENROUTER_PROVIDER_ID:
        prefix = f"{_OPENROUTER_PROVIDER_ID}/"
        while cleaned.lower().startswith(prefix) and cleaned.count("/") >= 2:
            tail = cleaned[len(prefix) :]
            if not tail:
                break
            cleaned = tail
        return cleaned

    while "/" in cleaned:
        head, tail = cleaned.split("/", 1)
        if head.lower() == pid_lower and tail:
            cleaned = tail
        else:
            break
    return cleaned


def _validate_non_negative_cost(name: str, value: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite non-negative number")
    coerced = float(value)
    if not math.isfinite(coerced) or coerced < 0.0:
        raise ValueError(f"{name} must be a finite non-negative number, got {value!r}")
    return 0.0 if coerced == 0.0 else coerced


@dataclass(frozen=True, slots=True)
class ModelIdentity:
    """Immutable canonical model identity independent of wire route rewriting."""

    provider_id: str
    raw_model: str

    def __post_init__(self) -> None:
        pid = self.provider_id.strip()
        raw = _normalize_raw_model(pid, self.raw_model)
        if not raw:
            raise ValueError("raw_model must be a non-empty string")
        object.__setattr__(self, "provider_id", pid)
        object.__setattr__(self, "raw_model", raw)

    @classmethod
    def from_provider_model(cls, provider_id: str, raw_model: str) -> ModelIdentity:
        """Build a canonical identity from explicit provider id and raw model id."""
        return cls(provider_id=provider_id, raw_model=raw_model)

    @property
    def qualified_id(self) -> str:
        """Canonical ``provider_id/raw_model`` identifier (or bare ``raw_model`` when provider is empty)."""
        return f"{self.provider_id}/{self.raw_model}" if self.provider_id else self.raw_model


@dataclass(frozen=True, slots=True)
class ModelPricing:
    """Call-scoped per-token USD pricing overrides (including legal $0.0 free rates)."""

    input_cost_per_token: float
    output_cost_per_token: float
    cache_read_input_token_cost: float | None = None
    cache_creation_input_token_cost: float | None = None

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "input_cost_per_token",
            _validate_non_negative_cost("input_cost_per_token", self.input_cost_per_token),
        )
        object.__setattr__(
            self,
            "output_cost_per_token",
            _validate_non_negative_cost("output_cost_per_token", self.output_cost_per_token),
        )
        if self.cache_read_input_token_cost is not None:
            object.__setattr__(
                self,
                "cache_read_input_token_cost",
                _validate_non_negative_cost("cache_read_input_token_cost", self.cache_read_input_token_cost),
            )
        if self.cache_creation_input_token_cost is not None:
            object.__setattr__(
                self,
                "cache_creation_input_token_cost",
                _validate_non_negative_cost("cache_creation_input_token_cost", self.cache_creation_input_token_cost),
            )

    @classmethod
    def from_per_million(
        cls,
        input_per_million: float,
        output_per_million: float,
        *,
        cache_read_per_million: float | None = None,
        cache_write_per_million: float | None = None,
    ) -> ModelPricing:
        """Construct per-token pricing from USD-per-million rates."""
        return cls(
            input_cost_per_token=_validate_non_negative_cost("input_per_million", input_per_million) / 1_000_000,
            output_cost_per_token=_validate_non_negative_cost("output_per_million", output_per_million) / 1_000_000,
            cache_read_input_token_cost=(
                _validate_non_negative_cost("cache_read_per_million", cache_read_per_million) / 1_000_000
                if cache_read_per_million is not None
                else None
            ),
            cache_creation_input_token_cost=(
                _validate_non_negative_cost("cache_write_per_million", cache_write_per_million) / 1_000_000
                if cache_write_per_million is not None
                else None
            ),
        )


@dataclass(frozen=True, slots=True)
class ResolvedModelMetadata:
    """Immutable resolved model facts bound to a leaf chat model instance."""

    identity: ModelIdentity | None = None
    max_context_tokens: int | None = None
    max_output_tokens: int | None = None
    window_source: WindowSource = "unknown"
    pricing: ModelPricing | None = None

    def __post_init__(self) -> None:
        if self.max_context_tokens is not None and (
            isinstance(self.max_context_tokens, bool)
            or not isinstance(self.max_context_tokens, int)
            or self.max_context_tokens <= 0
        ):
            raise ValueError(f"max_context_tokens must be a positive int, got {self.max_context_tokens!r}")
        if self.max_output_tokens is not None and (
            isinstance(self.max_output_tokens, bool)
            or not isinstance(self.max_output_tokens, int)
            or self.max_output_tokens <= 0
        ):
            raise ValueError(f"max_output_tokens must be a positive int, got {self.max_output_tokens!r}")

    def is_empty(self) -> bool:
        return (
            self.identity is None
            and self.max_context_tokens is None
            and self.max_output_tokens is None
            and self.pricing is None
            and self.window_source == "unknown"
        )

    def cache_key_payload(self) -> tuple[object, ...]:
        """Deterministic hashable representation for LLM instance cache keys."""
        id_part = (self.identity.provider_id, self.identity.raw_model) if self.identity is not None else None
        price_part = (
            (
                self.pricing.input_cost_per_token,
                self.pricing.output_cost_per_token,
                self.pricing.cache_read_input_token_cost,
                self.pricing.cache_creation_input_token_cost,
            )
            if self.pricing is not None
            else None
        )
        return (id_part, self.max_context_tokens, self.max_output_tokens, self.window_source, price_part)


@dataclass(frozen=True, slots=True)
class ResolvedContextWindow:
    """Three-state resolved context window (declared / catalog_inferred / unknown).

    ``tokens`` is ``None`` when ``source == 'unknown'`` so callers never mistake an
    estimated fallback for a declared limit; ``effective_tokens`` supplies the single
    SSOT fallback ``DEFAULT_MAX_CONTEXT_TOKENS`` (128,000) for budget arithmetic.
    """

    tokens: int | None
    source: WindowSource

    def __post_init__(self) -> None:
        if self.tokens is not None and (
            isinstance(self.tokens, bool) or not isinstance(self.tokens, int) or self.tokens <= 0
        ):
            raise ValueError(f"tokens must be a positive int or None, got {self.tokens!r}")
        if self.tokens is None and self.source != "unknown":
            raise ValueError(f"source must be 'unknown' when tokens is None, got {self.source!r}")

    @property
    def effective_tokens(self) -> int:
        return self.tokens if self.tokens is not None else DEFAULT_MAX_CONTEXT_TOKENS


__all__ = [
    "DEFAULT_MAX_CONTEXT_TOKENS",
    "ModelIdentity",
    "ModelPricing",
    "ResolvedContextWindow",
    "ResolvedModelMetadata",
    "WindowSource",
]
