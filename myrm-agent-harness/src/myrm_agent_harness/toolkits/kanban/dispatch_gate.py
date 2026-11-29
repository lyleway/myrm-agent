"""The question a kanban dispatcher asks its host before it claims a READY task.

[INPUT]
- .types::KanbanTask (POS: Kanban domain types.)

[OUTPUT]
- DispatchGate: Decides whether a READY task may be claimed right now.

[POS]
A task the gate refuses stays READY and is asked about again on the next wake cycle, so a task the host cannot run at
the moment (one that needs something the host has not set up) waits without taking a slot or failing, while the tasks
it can run go on.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from myrm_agent_harness.toolkits.kanban.types import KanbanTask


class DispatchGate(Protocol):
    """Decides whether a READY task may be claimed right now."""

    async def __call__(self, task: KanbanTask) -> bool:
        """Return True when ``task`` may be claimed now."""
        ...
