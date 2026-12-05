"""Background retries of the MCP servers whose last start failed slowly.

[INPUT]
- asyncio (stdlib): one retry task per pool key, on the event loop of the caller that asked for it
- connection_pool_types::MCPStartupBackoff (POS: the pool's connection, state and backoff models)

[OUTPUT]
- StartupProbes: refuses a start that would make its caller wait through a stall the pool already met, and retries it
  in the background, at most one retry at a time per pool key

[POS]
Internal support module for ``connection_manager.py``.
"""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Coroutine

    from .connection_pool_types import MCPStartupBackoff

logger = logging.getLogger(__name__)


class StartupProbes:
    """The background retries of servers whose last start failed slowly, at most one running per pool key.

    A server that hangs instead of refusing holds every caller that starts it for the whole connect budget, and the
    cooldown after a failure spares only the callers that arrive inside it. A caller that can go on without the
    server hands the start to a probe instead: the probe takes the wait on a task of its own, and the connection it
    makes is pooled like any other, so the first caller after a successful probe finds the server warm.
    """

    def __init__(self) -> None:
        self._tasks: dict[str, asyncio.Task[object]] = {}

    def defer_slow_failure(
        self,
        config_hash: str,
        backoff: MCPStartupBackoff,
        start: Callable[[], Coroutine[object, object, object]],
    ) -> None:
        """Refuse at once a start of *config_hash* whose latest attempt failed slowly, and have a probe retry it.

        Returns without doing anything when the latest attempt did not fail slowly: the caller starts the server
        itself. Otherwise raises ``RuntimeError``, the cooldown's own refusal while the cooldown runs, else after
        making sure that a probe is running.
        """
        last_error = backoff.slow_failure_error(config_hash)
        if last_error is None:
            return
        backoff.check_allowed(config_hash)
        self._ensure_running(config_hash, start)
        raise RuntimeError(
            f"MCP connection {config_hash[:12]} is retried in the background after a slow failed start: {last_error}"
        )

    def _ensure_running(self, config_hash: str, start: Callable[[], Coroutine[object, object, object]]) -> None:
        loop = asyncio.get_running_loop()
        running = self._tasks.get(config_hash)
        if running is not None and not running.done() and running.get_loop() is loop:
            return
        logger.info("[MCPStartupProbe] Retrying %s in the background after a slow failed start", config_hash[:16])
        task = loop.create_task(start())
        self._tasks[config_hash] = task
        task.add_done_callback(lambda done: self._settle(config_hash, done))

    def _settle(self, config_hash: str, task: asyncio.Task[object]) -> None:
        if self._tasks.get(config_hash) is task:
            del self._tasks[config_hash]
        error = None if task.cancelled() else task.exception()
        if error is not None:
            logger.warning("[MCPStartupProbe] Background start of %s failed: %s", config_hash[:16], error)

    async def cancel_all(self) -> None:
        """Cancel the probes running on this loop and wait until they have released their processes."""
        loop = asyncio.get_running_loop()
        running = [task for task in self._tasks.values() if task.get_loop() is loop]
        self._tasks.clear()
        for task in running:
            task.cancel()
        await asyncio.gather(*running, return_exceptions=True)
