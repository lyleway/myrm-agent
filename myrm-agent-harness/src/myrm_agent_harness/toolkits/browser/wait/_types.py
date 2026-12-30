"""Wait strategy types and metrics.


[INPUT]
- dataclasses::dataclass (POS: Python dataclass)
- enum::StrEnum (POS: string enum)
- typing::Literal, TypedDict (POS: type definitions)

[OUTPUT]
- ReasonType: what a wait confirmed
- DOMStableResult: DOM stability detection JavaScript return result
- WaitStrategy: wait strategy enum (5 types)
- WaitMetrics: wait metrics (frozen dataclass, full observability)

[POS]
Wait strategy type definitions. Provides shared type foundation for wait/__init__.py and wait/_impl.py.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Literal, TypedDict

# A reason names only what a probe confirmed; a probe that timed out or was never answered confirms nothing.
ReasonType = Literal["both", "quiet", "network_only", "capped"]


class DOMStableResult(TypedDict):
    """Result returned by the DOM stability detection JavaScript."""

    reason: str
    elapsed_ms: int
    mutation_count: int
    reset_count: int
    shadow_count: int


class WaitStrategy(StrEnum):
    """Available wait strategy types."""

    NETWORKIDLE = "networkidle"  # Network idle only
    DOM_STABLE = "dom_stable"  # DOM stability only
    HYBRID = "hybrid"  # DOM + network combined
    SMART = "smart"  # Adaptive (SPA-stable and networkidle fast path, hybrid fallback)
    SPA_STABLE = "spa_stable"  # SPA stability (network noise filter + MutationObserver)


@dataclass(frozen=True, slots=True)
class WaitMetrics:
    """Wait metrics (full observability).

    Attributes:
        strategy: Wait strategy used
        reason: What the wait confirmed
            - both: DOM stability and network idle were both confirmed
            - quiet: DOM stability was confirmed, network idle was not
            - network_only: network idle was confirmed, DOM stability was not
            - capped: nothing was confirmed before the budget ran out
        elapsed_ms: Actual wait duration (ms)
        network_idle_ms: Network idle duration (None if not confirmed or not used)
        dom_stable_ms: DOM stability duration (None if not confirmed or not used)
        dom_mutation_count: Total DOM mutations
        dom_reset_count: Number of quiet-window resets
        shadow_dom_count: Number of observed Shadow DOM roots
    """

    strategy: WaitStrategy
    reason: ReasonType
    elapsed_ms: int
    network_idle_ms: int | None = None
    dom_stable_ms: int | None = None
    dom_mutation_count: int = 0
    dom_reset_count: int = 0
    shadow_dom_count: int = 0

    def to_log_dict(self) -> dict[str, object]:
        """Convert to a JSON-friendly logging dict."""
        return {
            "strategy": self.strategy,
            "reason": self.reason,
            "elapsed_ms": self.elapsed_ms,
            "network_idle_ms": self.network_idle_ms,
            "dom_stable_ms": self.dom_stable_ms,
            "dom_mutation_count": self.dom_mutation_count,
            "dom_reset_count": self.dom_reset_count,
            "shadow_dom_count": self.shadow_dom_count,
        }
