"""Runtime tokens of a persistent background task: what its handler stops and steers the run with.

[INPUT]
- app.core.channel_bridge.persistent_background::is_persistent_background (POS: Whether a task's metadata marks it a persistent background task.)
- app.core.channel_bridge.setup::get_background_task_handler (POS: The handler that cancels and steers background tasks.) [lazy]

[OUTPUT]
- register_background_tokens: gives the handler the cancellation and steering tokens of a persistent background task's run
- unregister_background_tokens: takes them back when the run ends

[POS]
A persistent background task is stopped and steered from outside the run, through tokens the handler holds for the task id.
Both calls are no-ops for any other task, and neither raises: the tokens are control handles, so their absence must not
fail a run.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from app.core.channel_bridge.persistent_background import is_persistent_background

if TYPE_CHECKING:
    from myrm_agent_harness.toolkits.kanban.types import KanbanTask

logger = logging.getLogger(__name__)


def register_background_tokens(task: KanbanTask) -> None:
    if not is_persistent_background(task.metadata):
        return
    try:
        from myrm_agent_harness.utils.runtime.cancellation import CancellationToken
        from myrm_agent_harness.utils.runtime.steering import SteeringToken

        from app.core.channel_bridge.setup import get_background_task_handler

        handler = get_background_task_handler()
        if handler:
            handler.register_runtime_tokens(
                task.task_id,
                CancellationToken(),
                SteeringToken(),
            )
    except Exception:
        logger.debug("Could not register background tokens for %s", task.task_id[:8])


def unregister_background_tokens(task: KanbanTask) -> None:
    if not is_persistent_background(task.metadata):
        return
    try:
        from app.core.channel_bridge.setup import get_background_task_handler

        handler = get_background_task_handler()
        if handler:
            handler.unregister_runtime_tokens(task.task_id)
    except Exception:
        logger.debug("Could not unregister background tokens for %s", task.task_id[:8])
