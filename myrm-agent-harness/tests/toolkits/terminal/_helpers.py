"""Reading a terminal the way a test needs to: until a marker shows, or until the output ends."""

from __future__ import annotations

import asyncio
import sys
import tempfile
from pathlib import Path

from myrm_agent_harness.toolkits.terminal import Terminal

# Generous on purpose: a test that waits this long has failed, and a loaded CI host must not make a passing one flaky.
TIMEOUT_S = 15.0

# The directory every terminal in these tests starts in.
WORK_DIR = Path(tempfile.gettempdir())


def python_argv(code: str) -> list[str]:
    """Run ``code`` with this interpreter; the child needs nothing from the environment."""
    return [sys.executable, "-u", "-c", code]


async def read_until(terminal: Terminal, marker: bytes, *, timeout: float = TIMEOUT_S) -> bytes:
    """Everything the terminal wrote up to and including the chunk that completes ``marker``."""
    seen = b""
    async with asyncio.timeout(timeout):
        while marker not in seen:
            chunk = await terminal.read()
            if not chunk:
                raise AssertionError(f"output ended before {marker!r} showed; got {seen!r}")
            seen += chunk
    return seen


async def read_to_end(terminal: Terminal, *, timeout: float = TIMEOUT_S) -> bytes:
    """Everything the terminal writes until its output ends."""
    seen = b""
    async with asyncio.timeout(timeout):
        while chunk := await terminal.read():
            seen += chunk
    return seen
