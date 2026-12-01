"""The stop that cuts short the waits before a turn exists, shared by the runtimes that keep an agent process between turns.

[INPUT]
- toolkits.acp.types::AcpError, AcpErrorCode (POS: ACP runtime type definitions layer. Provides all ACP-related core abstractions and data structures, serving as the foundation for the entire ACP module.)

[OUTPUT]
- StopSignal: whether the person asked to stop, and ``guard``, a wait that the stop cuts short
- WaitStoppedError: a stop came before the awaited work finished
- stopped_error: the error a turn that was stopped ends with

[POS]
Before a turn exists a runtime waits on its agent several times (the handshake, opening the session or thread,
accepting the turn), each bounded only by its own timeout, and there is nothing yet to interrupt. The signal ends
whichever of those waits a stop arrives in, at once. Once the turn exists each agent protocol stops it its own way.
"""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine

from myrm_agent_harness.toolkits.acp.types import AcpError, AcpErrorCode


class WaitStoppedError(Exception):
    """A stop was asked for before the work being waited on finished; the work has been abandoned and has cleaned up."""


class StopSignal:
    """Whether the person asked to stop the turn this runtime is serving."""

    def __init__(self) -> None:
        self._asked = asyncio.Event()

    @property
    def requested(self) -> bool:
        return self._asked.is_set()

    def request(self) -> None:
        self._asked.set()

    def reset(self) -> None:
        """A new turn starts: an earlier stop is over."""
        self._asked.clear()

    async def guard[T](self, work: Coroutine[object, object, T]) -> T:
        """Await ``work`` unless a stop is asked for first.

        A stop that comes first cancels ``work`` and waits until it has cleaned up (a process that was being started
        is stopped with its process tree) before it raises. ``work`` that finished first is returned even when a stop
        arrived with it, and the caller honors that stop at its next check; ``work`` that failed after a stop is
        reported as the stop, since closing the connection is how the runtime ends a turn.

        Raises:
            WaitStoppedError: a stop was asked for before ``work`` finished.
        """
        if self._asked.is_set():
            work.close()
            raise WaitStoppedError
        task = asyncio.ensure_future(work)
        asking = asyncio.ensure_future(self._asked.wait())
        try:
            await asyncio.wait({task, asking}, return_when=asyncio.FIRST_COMPLETED)
            if task.done() and not (self._asked.is_set() and task.exception() is not None):
                return task.result()
            raise WaitStoppedError
        finally:
            asking.cancel()
            if not task.done():
                task.cancel()
                await asyncio.wait({task})
            if not task.cancelled():
                # Its failure, if any, was either raised above or is the consequence of the stop.
                task.exception()


def stopped_error() -> AcpError:
    """What a turn that was stopped ends with: not a failure of the agent, and not worth retrying."""
    return AcpError(AcpErrorCode.CANCELLED, "The turn was stopped before it finished")
