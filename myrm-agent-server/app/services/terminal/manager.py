"""The terminals this server keeps open for its users.

[INPUT]
- myrm_agent_harness.api.terminal::open_terminal, Terminal, TerminalSize (POS: starts a process on a pseudo terminal)
- app.services.terminal.launch::Launch (POS: what to run, where and with which environment)
- app.services.terminal.session::TerminalSession, SessionKind, SessionInfo (POS: one terminal with its watchers)
- app.services.terminal.errors::TerminalLimitError, TerminalNotFoundError, TerminalLaunchError, LaunchFailure (POS: failures)

[OUTPUT]
- TerminalManager: opens, lists, finds and ends terminals, per user
- terminal_manager: the server's manager
- close_all_terminals: ends every terminal at shutdown

[POS]
The registry behind the terminal API. A terminal belongs to the user who opened it and to nobody else: another user's id
is the same as no id. A terminal nobody is attached to is not kept forever, and one that has ended stays readable for a
while so that the person who closed the tab can come back to its last output; each is ended by a timer of its own, so
no background task runs while there is nothing to keep.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Awaitable, Callable
from functools import lru_cache
from pathlib import Path

from myrm_agent_harness.api.terminal import Terminal, TerminalSize, open_terminal

from app.services.terminal.errors import LaunchFailure, TerminalLaunchError, TerminalLimitError, TerminalNotFoundError
from app.services.terminal.launch import Launch
from app.services.terminal.session import SessionInfo, SessionKind, TerminalSession

logger = logging.getLogger(__name__)

_MAX_RUNNING_PER_USER = 8
_MAX_TERMINALS = 32
_EXITED_RETENTION_SECONDS = 300.0
_DETACHED_TTL_SECONDS = 6 * 3600.0

type Opener = Callable[..., Awaitable[Terminal]]


class TerminalManager:
    """The terminals of every user of this server."""

    def __init__(
        self,
        *,
        opener: Opener = open_terminal,
        max_running_per_user: int = _MAX_RUNNING_PER_USER,
        max_terminals: int = _MAX_TERMINALS,
        exited_retention_seconds: float = _EXITED_RETENTION_SECONDS,
        detached_ttl_seconds: float = _DETACHED_TTL_SECONDS,
    ) -> None:
        self._open = opener
        self._max_running_per_user = max_running_per_user
        self._max_terminals = max_terminals
        self._exited_retention = exited_retention_seconds
        self._detached_ttl = detached_ttl_seconds
        self._sessions: dict[str, TerminalSession] = {}
        self._timers: dict[str, asyncio.TimerHandle] = {}
        self._removals: set[asyncio.Task[None]] = set()
        self._creating = asyncio.Lock()

    async def create(
        self,
        user_id: str,
        launch: Launch,
        *,
        kind: SessionKind,
        size: TerminalSize,
        chat_id: str | None = None,
        backend: str | None = None,
        account: str | None = None,
    ) -> TerminalSession:
        """Open a terminal for ``user_id``.

        Raises:
            TerminalLimitError: the user or the server has as many terminals as it allows.
            TerminalLaunchError: the program of the launch cannot be started.
            TerminalUnavailableError: the host cannot create pseudo terminals.
        """
        async with self._creating:
            self._check_limits(user_id)
            terminal = await self._start(launch, size)
            session = TerminalSession(
                terminal,
                session_id=uuid.uuid4().hex,
                user_id=user_id,
                kind=kind,
                program=Path(launch.argv[0]).stem,
                size=size,
                chat_id=chat_id,
                backend=backend,
                account=account,
                on_change=self._on_change,
            )
            self._sessions[session.id] = session
            self._on_change(session)
            logger.info("Terminal %s opened (%s)", session.id, kind.value)
            return session

    def get(self, user_id: str, session_id: str) -> TerminalSession:
        """The terminal ``session_id`` of ``user_id``; another user's terminal is not found."""
        session = self._sessions.get(session_id)
        if session is None or session.user_id != user_id:
            raise TerminalNotFoundError("Terminal not found")
        return session

    def sessions_of(self, user_id: str, *, chat_id: str | None = None) -> list[SessionInfo]:
        """The terminals of ``user_id``, oldest first; with ``chat_id``, those opened for that chat."""
        infos = [
            session.info()
            for session in self._sessions.values()
            if session.user_id == user_id and (chat_id is None or session.chat_id == chat_id)
        ]
        return sorted(infos, key=lambda info: info.created_at)

    async def kill(self, user_id: str, session_id: str) -> None:
        """End the terminal and forget it."""
        await self._remove(self.get(user_id, session_id))

    async def close_all(self) -> None:
        """End every terminal, for the shutdown of the server."""
        for handle in self._timers.values():
            handle.cancel()
        self._timers.clear()
        sessions = list(self._sessions.values())
        self._sessions.clear()
        await asyncio.gather(*(self._close(session) for session in sessions), *self._removals)

    def _check_limits(self, user_id: str) -> None:
        running = sum(1 for s in self._sessions.values() if s.user_id == user_id and s.exit_code is None)
        if running >= self._max_running_per_user:
            raise TerminalLimitError("Too many terminals are open; close one first")
        if len(self._sessions) >= self._max_terminals:
            raise TerminalLimitError("The server has as many terminals open as it allows")

    async def _start(self, launch: Launch, size: TerminalSize) -> Terminal:
        try:
            return await self._open(launch.argv, cwd=launch.cwd, env=launch.env, size=size)
        except (FileNotFoundError, PermissionError) as exc:
            raise TerminalLaunchError(LaunchFailure.UNUSABLE, f"The terminal's program could not be started: {exc}") from exc

    def _on_change(self, session: TerminalSession) -> None:
        """Arm the timer a session is kept for: after it has ended, or while nobody is attached to it."""
        self._disarm(session.id)
        if session.id not in self._sessions:
            return
        if session.exit_code is not None:
            delay = self._exited_retention
        elif session.attached == 0:
            delay = self._detached_ttl
        else:
            return
        self._timers[session.id] = asyncio.get_running_loop().call_later(delay, self._expire, session)

    def _disarm(self, session_id: str) -> None:
        handle = self._timers.pop(session_id, None)
        if handle is not None:
            handle.cancel()

    def _expire(self, session: TerminalSession) -> None:
        task = asyncio.get_running_loop().create_task(self._remove(session), name=f"terminal-expire-{session.id}")
        self._removals.add(task)
        task.add_done_callback(self._removals.discard)

    async def _remove(self, session: TerminalSession) -> None:
        self._sessions.pop(session.id, None)
        self._disarm(session.id)
        await self._close(session)

    @staticmethod
    async def _close(session: TerminalSession) -> None:
        try:
            await session.close()
        except Exception:
            logger.warning("Terminal %s did not close cleanly", session.id, exc_info=True)
        else:
            logger.info("Terminal %s closed", session.id)


@lru_cache(maxsize=1)
def terminal_manager() -> TerminalManager:
    """The server's terminals."""
    return TerminalManager()


async def close_all_terminals() -> None:
    """End every terminal of the server. Does nothing when no terminal was ever opened."""
    if terminal_manager.cache_info().currsize:
        await terminal_manager().close_all()
