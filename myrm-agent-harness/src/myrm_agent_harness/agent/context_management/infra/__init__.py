"""Context management infrastructure: shared types, budget management, session locks, and optional cache metrics persistence.

[INPUT]
- myrm_agent_harness.agent.context_management.infra.compactor_guard::CompactorPreflightFence, CompactorSafetyVerdict (POS: pre-compaction safety fence and verdict)

[OUTPUT]
- CompactorPreflightFence, CompactorSafetyVerdict: lazy re-exports from compactor_guard

[POS]
Package facade for context-management infrastructure types; heavy submodules load on first attribute access.
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from myrm_agent_harness.agent.context_management.infra.compactor_guard import (
        CompactorPreflightFence,
        CompactorSafetyVerdict,
    )

_EXPORTS: dict[str, tuple[str, str]] = {
    "CompactorPreflightFence": ("myrm_agent_harness.agent.context_management.infra.compactor_guard", "CompactorPreflightFence"),
    "CompactorSafetyVerdict": ("myrm_agent_harness.agent.context_management.infra.compactor_guard", "CompactorSafetyVerdict"),
}

__all__ = [
    "CompactorPreflightFence",
    "CompactorSafetyVerdict",
]


def __getattr__(name: str) -> object:
    try:
        module_name, attr_name = _EXPORTS[name]
    except KeyError as exc:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}") from exc

    value = getattr(import_module(module_name), attr_name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(__all__ + [name for name in globals() if not name.startswith("_")]))
