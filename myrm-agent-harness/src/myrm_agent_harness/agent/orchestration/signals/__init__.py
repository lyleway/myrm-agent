"""Orchestration signal schemas — control plane, not Action Tools.

[POS]
Re-exports orchestration signal names and schema builders for Verifier
orchestrators (see signals/_ARCH.md).
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from myrm_agent_harness.agent.orchestration.signals.catalog import (
        ORCHESTRATION_SIGNAL_NAMES,
        SUBMIT_VERDICT_SIGNAL,
        VERIFIER_SIGNAL_NAMES,
    )
    from myrm_agent_harness.agent.orchestration.signals.verifier import (
        SUBMIT_VERDICT_SIGNAL_NAME,
        create_submit_verdict_tool,
    )

_EXPORTS: dict[str, tuple[str, str]] = {
    "ORCHESTRATION_SIGNAL_NAMES": ("myrm_agent_harness.agent.orchestration.signals.catalog", "ORCHESTRATION_SIGNAL_NAMES"),
    "SUBMIT_VERDICT_SIGNAL": ("myrm_agent_harness.agent.orchestration.signals.catalog", "SUBMIT_VERDICT_SIGNAL"),
    "SUBMIT_VERDICT_SIGNAL_NAME": ("myrm_agent_harness.agent.orchestration.signals.verifier", "SUBMIT_VERDICT_SIGNAL_NAME"),
    "VERIFIER_SIGNAL_NAMES": ("myrm_agent_harness.agent.orchestration.signals.catalog", "VERIFIER_SIGNAL_NAMES"),
    "create_submit_verdict_tool": ("myrm_agent_harness.agent.orchestration.signals.verifier", "create_submit_verdict_tool"),
}

__all__ = [
    "ORCHESTRATION_SIGNAL_NAMES",
    "SUBMIT_VERDICT_SIGNAL",
    "SUBMIT_VERDICT_SIGNAL_NAME",
    "VERIFIER_SIGNAL_NAMES",
    "create_submit_verdict_tool",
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
