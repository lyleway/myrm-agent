"""Prompt-cache-preserving ephemeral session delta memory suite.

Decouples SystemPrompt frozen snapshot preservation from real-time turn corrections.
Deltas are held in a transient buffer and injected safely at the Human tail.

[INPUT]
- toolkits.memory.ephemeral_delta.delta_store::EphemeralDeltaStore (POS: In-memory, session-scoped transient
  buffer for prompt-cache-preserving deltas.)
- toolkits.memory.ephemeral_delta.models::DeltaActionKind, EphemeralDeltaBufferSnapshot, EphemeralDeltaItem
  (POS: Types and models for ephemeral delta.)
- toolkits.memory.ephemeral_delta.tail_injector::HumanTailDeltaInjector (POS: Injects active ephemeral session
  deltas at the tail of the final HumanMessage.)

[OUTPUT]
- Re-exports: DeltaActionKind, EphemeralDeltaBufferSnapshot, EphemeralDeltaItem, EphemeralDeltaStore, HumanTailDeltaInjector

[POS]
Prompt-cache-preserving ephemeral session delta memory suite.
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from myrm_agent_harness.toolkits.memory.ephemeral_delta.delta_store import EphemeralDeltaStore
    from myrm_agent_harness.toolkits.memory.ephemeral_delta.models import (
        DeltaActionKind,
        EphemeralDeltaBufferSnapshot,
        EphemeralDeltaItem,
    )
    from myrm_agent_harness.toolkits.memory.ephemeral_delta.notify import (
        clear_ephemeral_deltas_for_session,
        record_ephemeral_memory_delta,
    )
    from myrm_agent_harness.toolkits.memory.ephemeral_delta.shared_store import (
        configure_ephemeral_delta_persistence,
        ensure_ephemeral_deltas_hydrated,
        get_shared_ephemeral_delta_store,
    )
    from myrm_agent_harness.toolkits.memory.ephemeral_delta.tail_injector import HumanTailDeltaInjector

_EXPORTS: dict[str, tuple[str, str]] = {
    "DeltaActionKind": ("myrm_agent_harness.toolkits.memory.ephemeral_delta.models", "DeltaActionKind"),
    "EphemeralDeltaBufferSnapshot": ("myrm_agent_harness.toolkits.memory.ephemeral_delta.models", "EphemeralDeltaBufferSnapshot"),
    "EphemeralDeltaItem": ("myrm_agent_harness.toolkits.memory.ephemeral_delta.models", "EphemeralDeltaItem"),
    "EphemeralDeltaStore": ("myrm_agent_harness.toolkits.memory.ephemeral_delta.delta_store", "EphemeralDeltaStore"),
    "HumanTailDeltaInjector": ("myrm_agent_harness.toolkits.memory.ephemeral_delta.tail_injector", "HumanTailDeltaInjector"),
    "clear_ephemeral_deltas_for_session": ("myrm_agent_harness.toolkits.memory.ephemeral_delta.notify", "clear_ephemeral_deltas_for_session"),
    "configure_ephemeral_delta_persistence": ("myrm_agent_harness.toolkits.memory.ephemeral_delta.shared_store", "configure_ephemeral_delta_persistence"),
    "ensure_ephemeral_deltas_hydrated": ("myrm_agent_harness.toolkits.memory.ephemeral_delta.shared_store", "ensure_ephemeral_deltas_hydrated"),
    "get_shared_ephemeral_delta_store": ("myrm_agent_harness.toolkits.memory.ephemeral_delta.shared_store", "get_shared_ephemeral_delta_store"),
    "record_ephemeral_memory_delta": ("myrm_agent_harness.toolkits.memory.ephemeral_delta.notify", "record_ephemeral_memory_delta"),
}

__all__ = [
    "DeltaActionKind",
    "EphemeralDeltaBufferSnapshot",
    "EphemeralDeltaItem",
    "EphemeralDeltaStore",
    "HumanTailDeltaInjector",
    "clear_ephemeral_deltas_for_session",
    "configure_ephemeral_delta_persistence",
    "ensure_ephemeral_deltas_hydrated",
    "get_shared_ephemeral_delta_store",
    "record_ephemeral_memory_delta",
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
