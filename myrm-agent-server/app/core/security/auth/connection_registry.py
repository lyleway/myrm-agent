"""
[INPUT]
- (stdlib only)

[OUTPUT]
- CredentialClass: the three kinds of credential an authenticated realtime connection is admitted on
- TrackedConnection: one registered connection, the callable that closes it, and the event set once that close went out or failed
- ConnectionRegistry: live connections per credential class plus a generation counter per class
- connection_registry: process singleton

[POS]
Admission is checked once, when a connection opens, so rotating a credential's key stops new admissions but leaves
open WebSockets and event streams alive. This registry is what lets a revocation reach them: the guard registers each
authenticated connection under the class of credential that admitted it, and ``revoke`` closes every connection of the
revoked classes.
Each class also has a generation, bumped by ``revoke``. A guard snapshots the generations when a request enters and
asks ``revoked_since`` right before registering its connection, so a connection admitted on the old credential whose
registration lands after the revocation ran is closed instead of surviving. All of it runs on the event loop thread:
``revoke`` bumps the generations and takes the live connections without awaiting, and the guard re-checks and registers
without awaiting, so a connection is either in the set ``revoke`` takes or sees the bumped generation.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from enum import StrEnum

logger = logging.getLogger(__name__)

# Revoked connections are closed concurrently and ``revoke`` waits this long for all of them together. A peer that
# stopped reading holds its own close back; its task is left to finish on its own, because cancelling a blocked ``send``
# makes the server log the cancellation as an unhandled application error.
CLOSE_TIMEOUT_SECONDS = 1.0


class CredentialClass(StrEnum):
    """The credential an authenticated connection was admitted on, i.e. what revoking it must cut off."""

    BROWSER = "browser"
    PAIR = "pair"
    OPEN_NETWORK = "open_network"


_INDEX = {credential_class: index for index, credential_class in enumerate(CredentialClass)}

Generations = tuple[int, ...]


@dataclass(eq=False, slots=True)
class TrackedConnection:
    """A connection the registry may have to close; ``revoked`` is set before its close is sent, ``closed`` once the attempt
    ended: the close went out, or failed because the peer is gone."""

    credential_class: CredentialClass
    close: Callable[[], Awaitable[None]]
    revoked: bool = False
    closed: asyncio.Event = field(default_factory=asyncio.Event, init=False, repr=False)

    async def close_quietly(self) -> None:
        """Send the close; a peer that is already gone is not an error, the connection is marked revoked either way."""
        try:
            await self.close()
        except Exception:
            logger.debug("Closing a revoked connection failed", exc_info=True)
        finally:
            self.closed.set()


class ConnectionRegistry:
    """Live connections by credential class, and the generation each class has reached."""

    def __init__(self) -> None:
        self._generation = [0] * len(_INDEX)
        self._live: dict[CredentialClass, set[TrackedConnection]] = {
            credential_class: set() for credential_class in CredentialClass
        }
        # The event loop keeps only weak references to tasks; closes still running after the wait need a strong one.
        self._closing: set[asyncio.Task[None]] = set()

    def generations(self) -> Generations:
        return tuple(self._generation)

    def revoked_since(self, snapshot: Generations, credential_class: CredentialClass) -> bool:
        """Whether ``credential_class`` was revoked after ``snapshot`` was taken."""
        index = _INDEX[credential_class]
        return self._generation[index] != snapshot[index]

    def register(self, connection: TrackedConnection) -> None:
        self._live[connection.credential_class].add(connection)

    def unregister(self, connection: TrackedConnection) -> None:
        self._live[connection.credential_class].discard(connection)

    def live_count(self) -> int:
        """How many connections are registered; what the tests read to see that every way a connection ends removes it."""
        return sum(len(connections) for connections in self._live.values())

    async def revoke(self, classes: Iterable[CredentialClass]) -> int:
        """Revoke ``classes``: bump their generations, mark their live connections revoked and close them; return how many.

        The connections are marked and unregistered before any close is awaited, so a connection that opens during the
        wait is judged by the new generation, and a handler that sends after the mark gets an error instead of
        writing behind the close.
        """
        victims: list[TrackedConnection] = []
        for credential_class in set(classes):
            self._generation[_INDEX[credential_class]] += 1
            live = self._live[credential_class]
            victims.extend(live)
            live.clear()
        for connection in victims:
            connection.revoked = True
        if not victims:
            return 0
        closes = [asyncio.create_task(connection.close_quietly()) for connection in victims]
        self._closing.update(closes)
        for close in closes:
            close.add_done_callback(self._closing.discard)
        _, unfinished = await asyncio.wait(closes, timeout=CLOSE_TIMEOUT_SECONDS)
        if unfinished:
            logger.warning(
                "%d revoked connection(s) were still closing after %.0f s; each finishes once its peer reads or disconnects",
                len(unfinished),
                CLOSE_TIMEOUT_SECONDS,
            )
        return len(victims)


connection_registry = ConnectionRegistry()
