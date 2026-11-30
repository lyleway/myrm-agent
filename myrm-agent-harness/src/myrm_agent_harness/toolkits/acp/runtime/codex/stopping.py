"""How a Codex turn is stopped: the signal that cuts the waits before the turn exists short, and the interrupt that ends the turn itself.

[INPUT]
- toolkits.acp.runtime.codex.connection::AppServerConnection (POS: One running Codex app-server process, started and greeted)
- toolkits.acp.runtime.codex.rpc::RPC_FAILURES (POS: A JSON-RPC peer over the stdio of Codex's app server)
- toolkits.acp.runtime.codex.wire::as_obj, as_str (POS: Typed reads of the decoded JSON that Codex's app server sends)

[OUTPUT]
- StopSignal: whether the person asked to stop, and ``guard``, a wait that the stop cuts short
- WaitStoppedError: a stop came before the awaited work finished
- RunningTurn: the turn a stop addresses
- interrupt, stop_turn, end_abandoned: ask the server to end a turn, and how long each caller waits for it to do so

[POS]
The stopping half of CodexRuntime. Before a turn exists the runtime waits on the server four times (the handshake, the
read of the user's config, opening the thread, accepting the turn), each bounded only by its own timeout of up to half
a minute; the signal ends whichever of them a stop arrives in, at once. Once the turn exists it is stopped by
interrupting it on the server.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Coroutine
from contextlib import aclosing
from dataclasses import dataclass, field

from myrm_agent_harness.toolkits.acp.runtime.codex.connection import AppServerConnection
from myrm_agent_harness.toolkits.acp.runtime.codex.rpc import RPC_FAILURES
from myrm_agent_harness.toolkits.acp.runtime.codex.wire import as_obj, as_str

logger = logging.getLogger(__name__)

_INTERRUPT_SECONDS = 5.0
# A turn that was told to stop and still runs after this long is stopped by stopping the server.
_STOP_GRACE_SECONDS = 10.0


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

        A stop that comes first cancels ``work`` and waits until it has cleaned up (a server that was being started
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


@dataclass(slots=True)
class RunningTurn:
    """The turn this runtime is serving: what a stop needs to address it, and whether it already asked."""

    thread_id: str
    turn_id: str
    interrupting: bool = False
    # Set when the turn's stream is over, whichever way it ended.
    ended: asyncio.Event = field(default_factory=asyncio.Event)


async def interrupt(owner: str, connection: AppServerConnection | None, turn: RunningTurn) -> None:
    """Ask the server to end ``turn`` (once); the server answers with the turn's end, which the stream reads."""
    if connection is None or turn.interrupting:
        return
    turn.interrupting = True
    try:
        await connection.peer.request(
            "turn/interrupt", {"threadId": turn.thread_id, "turnId": turn.turn_id}, timeout=_INTERRUPT_SECONDS
        )
    except RPC_FAILURES:
        logger.info("codex_interrupt_not_taken name=%s turn=%s", owner, turn.turn_id, exc_info=True)


async def stop_turn(owner: str, connection: AppServerConnection | None, turn: RunningTurn) -> bool:
    """Interrupt ``turn`` and wait for its stream to end; False when it did not end within the grace."""
    await interrupt(owner, connection, turn)
    try:
        async with asyncio.timeout(_STOP_GRACE_SECONDS):
            await turn.ended.wait()
    except TimeoutError:
        return False
    return True


async def end_abandoned(owner: str, connection: AppServerConnection, turn: RunningTurn) -> bool:
    """Interrupt a turn nobody reads any more and wait for the server to report its end; False when it did not in time."""
    await interrupt(owner, connection, turn)
    try:
        async with (
            asyncio.timeout(_STOP_GRACE_SECONDS),
            aclosing(connection.peer.notifications(_STOP_GRACE_SECONDS)) as feed,
        ):
            async for notification in feed:
                if (
                    notification is not None
                    and notification.method == "turn/completed"
                    and as_str(as_obj(notification.params.get("turn")).get("id")) == turn.turn_id
                ):
                    return True
    except TimeoutError:
        pass
    return False
