"""Whether a kanban task could actually run right now.

[INPUT]
- app.core.channel_bridge.config_loader::load_user_configs (POS: User config snapshot, 30 s TTL cache.)
- app.core.channel_bridge.model_resolver::resolve_model_config (POS: Model config resolution; raises ConfigIncompleteError when nothing is configured.)
- myrm_agent_harness.toolkits.kanban.types::KanbanTask (POS: the task a dispatcher asks about.)

[OUTPUT]
- dispatch_allowed: True when the saved provider/model configuration can launch any task.
- task_dispatchable: True when this task can run now; the per-task gate of the dispatchers.

[POS]
Dispatch gate for the kanban dispatchers. A server with no provider configured cannot run a task that needs a
model, so the dispatchers hold such READY tasks instead of claiming them and recording a failure per task on
every boot (a 390-task board produced 390 failure rows and ~78k log lines that way).

The question is asked per task, because what a task needs differs. A task that runs on an external agent needs no
model at all (the agent brings its own login), so it runs on a server with no provider configured, which is the
whole setup of a user who only has a CLI subscription. A task that needs the built-in worker needs a provider;
a missing *default* model holds only the tasks that do not pin a model of their own, since a pinned one still resolves.

Every board's dispatcher asks this for every READY task on each wake cycle, so the configuration verdict is memoised
for a few seconds and concurrent callers share one evaluation: hundreds of boards must not query the config table at once.
"""

from __future__ import annotations

import asyncio
import time
from enum import StrEnum
from functools import partial
from typing import TYPE_CHECKING
from weakref import WeakKeyDictionary

from myrm_agent_harness.api import ConfigIncompleteError
from myrm_agent_harness.utils.logger_utils import get_agent_logger

if TYPE_CHECKING:
    from myrm_agent_harness.toolkits.kanban.types import KanbanTask

logger = get_agent_logger(__name__)


class _Verdict(StrEnum):
    """What the saved configuration can launch for a task that needs a model."""

    OPEN = "open"
    # A provider exists but no default model: only a task that pins its own model resolves.
    PINNED_ONLY = "pinned_only"
    CLOSED = "closed"


# One evaluation per window, shared by every board. The underlying config snapshot has a 30 s TTL of
# its own, so a longer window here would only delay the first task of a freshly configured install.
_CACHE_TTL_SECONDS = 3.0
_cached: tuple[float, _Verdict] | None = None
# A single-flight slot per event loop: an asyncio.Task belongs to the loop that created it, and this
# module is process-global (tests and background loops each run their own loop).
_inflight: WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Task[_Verdict]] = WeakKeyDictionary()

_DEFAULT_MODEL_MISSING = "default_model_not_configured"


def reset_cache() -> None:
    """Drop the memoised answer (tests, and after a config write)."""
    global _cached
    _cached = None
    _inflight.clear()


async def _evaluate() -> _Verdict | None:
    """A definitive verdict, None when the configuration could not be read."""
    from app.core.channel_bridge.config_loader import load_user_configs
    from app.core.channel_bridge.model_resolver import resolve_model_config

    try:
        configs = await load_user_configs()
        resolve_model_config(configs.providers_dict)
    except ConfigIncompleteError as exc:
        if exc.error_code == _DEFAULT_MODEL_MISSING:
            # A task that pins its own model resolves without a default: the runner passes the override
            # into the same resolver. Only the tasks that do not pin one are held.
            return _Verdict.PINNED_ONLY
        return _Verdict.CLOSED
    except Exception as exc:  # noqa: BLE001 - the gate must never raise into a dispatch loop
        # A read that fails (SQLite lock contention, a half-written config) says nothing about the
        # model configuration; treating it as "allowed" would flap the gate and letting it raise
        # would kill the loop. Keep the previous verdict.
        logger.warning("Kanban dispatch gate could not read the model configuration: %s", exc)
        return None
    return _Verdict.OPEN


async def _evaluate_and_store() -> _Verdict:
    global _cached
    verdict = await _evaluate()
    if verdict is None:
        # Unreadable. One retry, then fail open: silently holding every queued task forever is
        # worse than letting the runner report the same configuration error the user must fix.
        await asyncio.sleep(0.2)
        verdict = await _evaluate()
    if verdict is None:
        logger.warning("Kanban dispatch gate stays unreadable; letting queued tasks reach the runner")
        verdict = _Verdict.OPEN
    _cached = (time.monotonic(), verdict)
    return verdict


async def _verdict() -> _Verdict:
    cached = _cached
    if cached is not None and time.monotonic() - cached[0] < _CACHE_TTL_SECONDS:
        return cached[1]

    loop = asyncio.get_running_loop()
    inflight = _inflight.get(loop)
    if inflight is None:
        inflight = loop.create_task(_evaluate_and_store(), name="kanban-dispatch-gate")
        _inflight[loop] = inflight
        inflight.add_done_callback(partial(_forget, loop))
    return await asyncio.shield(inflight)


def _forget(loop: asyncio.AbstractEventLoop, task: asyncio.Task[_Verdict]) -> None:
    if _inflight.get(loop) is task:
        del _inflight[loop]


async def dispatch_allowed() -> bool:
    """True when the saved configuration can launch any task that needs a model.

    A read failure is retried once and then treated as allowed: the runner reports the same
    configuration error to the user, while an ungated hold would keep the queue silent forever.
    """
    return await _verdict() is _Verdict.OPEN


async def task_dispatchable(task: KanbanTask) -> bool:
    """Whether ``task`` can run now: an external-agent task always can, any other needs what the configuration launches."""
    if task.external_agent:
        return True
    verdict = await _verdict()
    return verdict is _Verdict.OPEN or (verdict is _Verdict.PINNED_ONLY and bool(task.model_override))
