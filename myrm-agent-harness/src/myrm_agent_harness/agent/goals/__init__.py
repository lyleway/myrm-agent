"""Goal engine exports.

[INPUT]
- .types::Goal, GoalStatus, GoalBudget, GoalAccountingOutcome, ContinuationDecision (POS: Goal data types)
- .protocol::GoalProvider (POS: GoalProvider protocol)
- .manager::GoalManager (POS: GoalManager implementation)
- .continuation::check_continuation (POS: Continuation guard chain)

[OUTPUT]
- Exports for the Goal engine.

[POS]
Package entry point for the Goal engine.
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from myrm_agent_harness.agent.goals.continuation import check_continuation
    from myrm_agent_harness.agent.goals.manager import GoalManager
    from myrm_agent_harness.agent.goals.protocols import GoalProvider
    from myrm_agent_harness.agent.goals.types import (
        ContinuationDecision,
        Goal,
        GoalAccountingOutcome,
        GoalBudget,
        GoalStatus,
    )

_EXPORTS: dict[str, tuple[str, str]] = {
    "ContinuationDecision": ("myrm_agent_harness.agent.goals.types", "ContinuationDecision"),
    "Goal": ("myrm_agent_harness.agent.goals.types", "Goal"),
    "GoalAccountingOutcome": ("myrm_agent_harness.agent.goals.types", "GoalAccountingOutcome"),
    "GoalBudget": ("myrm_agent_harness.agent.goals.types", "GoalBudget"),
    "GoalManager": ("myrm_agent_harness.agent.goals.manager", "GoalManager"),
    "GoalProvider": ("myrm_agent_harness.agent.goals.protocols", "GoalProvider"),
    "GoalStatus": ("myrm_agent_harness.agent.goals.types", "GoalStatus"),
    "check_continuation": ("myrm_agent_harness.agent.goals.continuation", "check_continuation"),
}

__all__ = [
    "ContinuationDecision",
    "Goal",
    "GoalAccountingOutcome",
    "GoalBudget",
    "GoalManager",
    "GoalProvider",
    "GoalStatus",
    "check_continuation",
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
