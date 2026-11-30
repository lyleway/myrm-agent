"""A terminal opens on the event loop the server serves on, and not only on the default one.

The server runs on uvloop, which does the child's setup in another order than the default loop: when the hook that makes
the pty the controlling terminal runs, the pty is not yet the child's standard input and no session has been started.
A terminal that opened only on the default loop would pass every other test and fail in every deployment.
"""

from __future__ import annotations

import asyncio
import os
import sys
import tempfile
from pathlib import Path

import pytest
from myrm_agent_harness.api.terminal import TerminalSize

from app.services.terminal.launch import Launch
from app.services.terminal.manager import TerminalManager
from app.services.terminal.session import SessionKind

# uvloop is not installed on Windows, which has no pty of this kind either.
uvloop = pytest.importorskip("uvloop")

# What a shell needs for job control: a session of its own, the pty as the controlling terminal, and the foreground.
_PROBE = (
    "import os; os.close(os.open('/dev/tty', os.O_RDWR));"
    "print('ctty', os.getsid(0) == os.getpid(), os.tcgetpgrp(0) == os.getpgrp(), flush=True)"
)


async def _output_of_a_terminal_running_the_probe() -> bytes:
    manager = TerminalManager()
    launch = Launch(
        argv=(sys.executable, "-c", _PROBE),
        cwd=Path(tempfile.gettempdir()),
        env={"PATH": os.environ.get("PATH", "")},
    )
    session = await manager.create("alice", launch, kind=SessionKind.SHELL, size=TerminalSize(columns=80, rows=24))
    try:
        attachment = session.attach()
        return attachment.replay + b"".join([chunk async for chunk in attachment])
    finally:
        await manager.close_all()


def test_a_terminal_opened_on_uvloop_leads_its_session_and_is_the_controlling_terminal_of_its_process() -> None:
    with asyncio.Runner(loop_factory=uvloop.new_event_loop) as runner:
        output = runner.run(_output_of_a_terminal_running_the_probe())

    assert output.strip() == b"ctty True True"
