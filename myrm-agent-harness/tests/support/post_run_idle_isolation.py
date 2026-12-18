"""End the idle-task writes a finished run leaves in the background before the test's event loop can close (a pytest plugin).

[INPUT]
- agent._internals._agent_helpers::_background_tasks (POS: the fire-and-forget tasks that queue a finished run's idle tasks in the SQLite registry)

[OUTPUT]
- settle_post_run_idle_tasks: runs the queueing tasks that are still pending to completion on the event loops that own them
- _settle_post_run_idle_tasks: autouse fixture; every test ends with no queueing task pending

[POS]
Registered from ``tests/conftest.py`` (``pytest_plugins``). A finished run queues its idle tasks without awaiting them,
and each queueing goes through an aiosqlite worker thread. The test returns first; when the module's event loop closes
while that thread is still executing, the thread posts its result to a closed loop and dies with ``Event loop is
closed``, which pytest reports as an unhandled thread exception against whichever test the worker runs next, one that
never touches a database. Settling the tasks at the end of the test that started them keeps every write inside the loop
that awaits it. A process that never imported the module has queued nothing, so nothing is imported here.
"""

from __future__ import annotations

import asyncio
import sys
from collections.abc import Iterator

import pytest

_AGENT_HELPERS = "myrm_agent_harness.agent._internals._agent_helpers"

# Queueing is a few small writes; one still pending after this long is stuck, and waiting longer would not end it.
_SETTLE_TIMEOUT_SECONDS = 30.0


def settle_post_run_idle_tasks() -> None:
    if _AGENT_HELPERS not in sys.modules:
        return
    from myrm_agent_harness.agent._internals import _agent_helpers

    pending_by_loop: dict[asyncio.AbstractEventLoop, list[asyncio.Task[object]]] = {}
    for task in list(_agent_helpers._background_tasks):
        if not task.done():
            pending_by_loop.setdefault(task.get_loop(), []).append(task)
    for loop, pending in pending_by_loop.items():
        # A loop closed with the task still pending can no longer run it.
        if not loop.is_closed():
            loop.run_until_complete(asyncio.wait(pending, timeout=_SETTLE_TIMEOUT_SECONDS))


@pytest.fixture(autouse=True)
def _settle_post_run_idle_tasks() -> Iterator[None]:
    yield
    settle_post_run_idle_tasks()
