"""Delegation budget state for scoped subagent runtime.

[INPUT]
- none (imports no other project module)

[OUTPUT]
- CHILD_LIMIT_TYPE: The ``limit_type`` of the refusal a manager gives while its in-flight children fill the limit.
- DelegationBudgetExceededError: Raised when a delegation tree exceeds runtime budget.
- DelegationBudgetState: Per-root-run descendant budget counter shared by child managers.

[POS]
Delegation budget guard. Tracks descendant spawn count for a root agent run without business-layer coupling.
"""

from __future__ import annotations

from dataclasses import dataclass

CHILD_LIMIT_TYPE = "max_children_per_agent"
"""``limit_type`` of a spawn refused because ``max_children_per_agent`` children are in flight.

Room frees as children finish, so unlike the descendant budget, which a run spends for good, it is a refusal to try
again later.
"""


class DelegationBudgetExceededError(Exception):
    """Raised when a subagent delegation budget would be exceeded."""


@dataclass(slots=True)
class DelegationBudgetState:
    """Shared descendant budget for one root delegation tree."""

    max_descendants: int = 20
    spawned_descendants: int = 0

    def reserve(self, count: int = 1) -> None:
        """Reserve descendant slots before spawning new subagents."""
        if count < 1:
            return
        next_count = self.spawned_descendants + count
        if next_count > self.max_descendants:
            raise DelegationBudgetExceededError(
                f"Delegation budget exceeded: requested {next_count}/{self.max_descendants} descendants"
            )
        self.spawned_descendants = next_count

    def snapshot(self) -> dict[str, int]:
        """Return a serializable budget snapshot for events and errors."""
        return {
            "max_descendants": self.max_descendants,
            "spawned_descendants": self.spawned_descendants,
        }
