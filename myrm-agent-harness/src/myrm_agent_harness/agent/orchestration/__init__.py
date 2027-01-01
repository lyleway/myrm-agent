"""Orchestration control plane — signals (not Action Tools).

[OUTPUT]
- signals: JSON schema contracts intercepted by orchestrators (Verifier)

[POS]
Separates control-plane LLM signals from Action Tools in ``tool_management/``.
Action Tools live in ``ToolRegistry`` + ``_TOOL_LAYERS``; orchestration signals do not.
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from myrm_agent_harness.agent.orchestration.signals.catalog import ORCHESTRATION_SIGNAL_NAMES

_EXPORTS: dict[str, tuple[str, str]] = {
    "ORCHESTRATION_SIGNAL_NAMES": ("myrm_agent_harness.agent.orchestration.signals.catalog", "ORCHESTRATION_SIGNAL_NAMES"),
}

__all__ = [
    "ORCHESTRATION_SIGNAL_NAMES",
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
