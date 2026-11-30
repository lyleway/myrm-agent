"""Hand a run's token usage and cost to the dispatcher that closes the run.

[INPUT]
- myrm_agent_harness.toolkits.kanban.types::KANBAN_RUN_TOKEN_USAGE_KEY, KANBAN_RUN_COST_USD_KEY (POS: the metadata keys the dispatcher takes a run's usage from)
- myrm_agent_harness.api::KanbanStore (POS: Kanban persistence protocol.)

[OUTPUT]
- record_run_usage: leave a run's usage on the stored task; never raises, since losing the figures must not fail a run that has finished

[POS]
The dispatcher closes a run on the task it reads back from the store, so usage set on the object the runner was given
is lost with the SQL store. A run's usage therefore goes onto the stored task as the run ends, and the dispatcher takes
it from there into the run record; what an earlier run left behind and never had taken is replaced by this run's own,
so usage is never attributed to the wrong run.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from myrm_agent_harness.toolkits.kanban.types import KANBAN_RUN_COST_USD_KEY, KANBAN_RUN_TOKEN_USAGE_KEY

if TYPE_CHECKING:
    from myrm_agent_harness.api import KanbanStore

logger = logging.getLogger(__name__)


async def record_run_usage(store: KanbanStore, task_id: str, *, usage: dict[str, int] | None, cost_usd: float | None) -> None:
    """Leave ``usage`` and ``cost_usd`` on the stored task for the run that is ending; ``None`` leaves no value."""
    try:
        task = await store.get_task(task_id)
        if task is None:
            return
        before = (task.metadata.get(KANBAN_RUN_TOKEN_USAGE_KEY), task.metadata.get(KANBAN_RUN_COST_USD_KEY))
        for key, value in ((KANBAN_RUN_TOKEN_USAGE_KEY, usage or None), (KANBAN_RUN_COST_USD_KEY, cost_usd)):
            if value is None:
                task.metadata.pop(key, None)
            else:
                task.metadata[key] = value
        if before != (task.metadata.get(KANBAN_RUN_TOKEN_USAGE_KEY), task.metadata.get(KANBAN_RUN_COST_USD_KEY)):
            await store.save_task(task)
    except Exception:
        logger.warning("Could not record the usage of a run of task %s", task_id[:8], exc_info=True)
