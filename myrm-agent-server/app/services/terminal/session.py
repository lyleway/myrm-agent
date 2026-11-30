"""A terminal that outlives the connections watching it.

[INPUT]
- myrm_agent_harness.api.terminal::Terminal, TerminalSize (POS: the pseudo terminal a process runs on)
- app.services.terminal.attachment::Attachment (POS: one client's view of the output)
- app.services.terminal.scrollback::Scrollback (POS: what a client that attaches later is shown first)

[OUTPUT]
- SessionInfo: the facts of a session a client lists
- TerminalSession: one running or ended terminal with its watchers

[POS]
A session owns the pseudo terminal and always reads it: output goes to the scrollback and to every attached client
whether or not anyone watches, so the shell never stops on a closed browser tab and the terminal's flow control only ever
reacts to the machine, not to a network. Attaching and detaching change nothing about the process; only ``close`` ends
it. A session that has ended stays readable (scrollback and exit code) until its owner removes it.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum

from myrm_agent_harness.api.terminal import Terminal, TerminalSize

from app.services.terminal.attachment import Attachment
from app.services.terminal.scrollback import Scrollback

logger = logging.getLogger(__name__)

_SCROLLBACK_BYTES = 1024 * 1024
# What one client may fall behind by before it is dropped. A page that renders output slower than the shell writes it
# holds up to this much in memory; past it the client attaches again and replays from the scrollback.
_ATTACHMENT_BACKLOG_BYTES = 4 * 1024 * 1024
_CLOSE_GRACE_SECONDS = 1.0


class SessionKind(StrEnum):
    """What a terminal was opened for."""

    SHELL = "shell"
    LOGIN = "login"


@dataclass(frozen=True, slots=True)
class SessionInfo:
    """The facts of a session a client lists. ``exit_code`` is ``None`` while the process runs."""

    id: str
    kind: SessionKind
    program: str
    chat_id: str | None
    backend: str | None
    account: str | None
    columns: int
    rows: int
    created_at: float
    exit_code: int | None


class TerminalSession:
    """A terminal and the clients attached to it."""

    def __init__(
        self,
        terminal: Terminal,
        *,
        session_id: str,
        user_id: str,
        kind: SessionKind,
        program: str,
        size: TerminalSize,
        chat_id: str | None,
        backend: str | None,
        account: str | None,
        on_change: Callable[[TerminalSession], None],
    ) -> None:
        self.id = session_id
        self.user_id = user_id
        self.chat_id = chat_id
        self._terminal = terminal
        self._kind = kind
        self._program = program
        self._backend = backend
        self._account = account
        self._size = size
        self._created_at = time.time()
        self._on_change = on_change
        self._scrollback = Scrollback(_SCROLLBACK_BYTES)
        self._attachments: set[Attachment] = set()
        self._exit_code: int | None = None
        self._closed = False
        self._pump_task = asyncio.get_running_loop().create_task(self._pump(), name=f"terminal-pump-{session_id}")

    @property
    def exit_code(self) -> int | None:
        return self._exit_code

    @property
    def attached(self) -> int:
        """How many clients are attached."""
        return len(self._attachments)

    def info(self) -> SessionInfo:
        return SessionInfo(
            id=self.id,
            kind=self._kind,
            program=self._program,
            chat_id=self.chat_id,
            backend=self._backend,
            account=self._account,
            columns=self._size.columns,
            rows=self._size.rows,
            created_at=self._created_at,
            exit_code=self._exit_code,
        )

    def attach(self) -> Attachment:
        """A client's view: the scrollback so far, then the output as it comes. Safe on a session that has ended.

        The snapshot and the registration happen in one step on the event loop, so no output is missed or repeated.
        """
        attachment = Attachment(self._scrollback.snapshot(), limit=_ATTACHMENT_BACKLOG_BYTES)
        if self._exit_code is not None:
            attachment.end(self._exit_code)
        else:
            self._attachments.add(attachment)
        self._on_change(self)
        return attachment

    def detach(self, attachment: Attachment) -> None:
        attachment.close()
        self._attachments.discard(attachment)
        self._on_change(self)

    async def write(self, data: bytes) -> None:
        """Type ``data`` into the terminal; ``BrokenPipeError`` when the process has ended."""
        await self._terminal.write(data)

    def resize(self, size: TerminalSize) -> None:
        self._terminal.resize(size)
        self._size = size

    async def close(self) -> None:
        """End the process and its jobs and wait for the output to be delivered. Idempotent."""
        if self._closed:
            return
        self._closed = True
        await self._terminal.close(grace_seconds=_CLOSE_GRACE_SECONDS)
        await asyncio.wait({self._pump_task})

    async def _pump(self) -> None:
        try:
            while chunk := await self._terminal.read():
                self._scrollback.append(chunk)
                for attachment in tuple(self._attachments):
                    if not attachment.offer(chunk):
                        self._attachments.discard(attachment)
            code = await self._terminal.wait()
        except Exception:
            logger.exception("Terminal %s failed while reading its output", self.id)
            with contextlib.suppress(Exception):
                await self._terminal.close(grace_seconds=_CLOSE_GRACE_SECONDS)
            code = self._terminal.returncode if self._terminal.returncode is not None else -1
        self._exit_code = code
        for attachment in self._attachments:
            attachment.end(code)
        self._attachments.clear()
        self._on_change(self)
