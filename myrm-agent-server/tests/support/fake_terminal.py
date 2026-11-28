"""A terminal the test drives by hand, for the code that owns terminals rather than the pseudo terminal under them.

[INPUT]
- myrm_agent_harness.api.terminal::Terminal, TerminalSize (POS: the handle a process on a pseudo terminal is driven through)

[OUTPUT]
- FakeTerminal: output, exit and failure are produced by the test; input, resizes and closes are recorded
- settle: let every task that can make progress do so
- wait_until: wait for something that a timer will bring about

[POS]
Test double for ``myrm_agent_harness.api.terminal.Terminal``. It keeps the contract the real handle has (output ends with
``b""`` once and the process has exited, ``write`` after the exit raises ``BrokenPipeError``, ``close`` is idempotent), so
a test of the session or the manager exercises their logic and not the double.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable

from myrm_agent_harness.api.terminal import Terminal, TerminalSize


async def settle() -> None:
    """Let the tasks that are ready run until each waits for something only the test can give them."""
    for _ in range(5):
        await asyncio.sleep(0)


async def wait_until(condition: Callable[[], bool], *, timeout: float = 5.0) -> None:
    """Wait until ``condition`` holds; a test that waits ``timeout`` seconds has failed."""
    async with asyncio.timeout(timeout):
        while not condition():
            await asyncio.sleep(0.01)


class FakeTerminal(Terminal):
    def __init__(self) -> None:
        self.written: list[bytes] = []
        self.sizes: list[TerminalSize] = []
        self.close_calls = 0
        self.fail_reads_with: Exception | None = None
        self._output: asyncio.Queue[bytes] = asyncio.Queue()
        self._returncode: int | None = None
        self._exited = asyncio.Event()

    @property
    def pid(self) -> int:
        return 4242

    @property
    def returncode(self) -> int | None:
        return self._returncode

    def emit(self, data: bytes) -> None:
        """The process writes ``data``."""
        self._output.put_nowait(data)

    def exit(self, code: int) -> None:
        """The process exits with ``code``; its output ends."""
        if self._returncode is None:
            self._returncode = code
            self._output.put_nowait(b"")
            self._exited.set()

    async def read(self) -> bytes:
        if self.fail_reads_with is not None:
            raise self.fail_reads_with
        return await self._output.get()

    async def write(self, data: bytes) -> None:
        if self._returncode is not None:
            raise BrokenPipeError("the process has exited")
        self.written.append(data)

    def resize(self, size: TerminalSize) -> None:
        self.sizes.append(size)

    async def wait(self) -> int:
        await self._exited.wait()
        assert self._returncode is not None
        return self._returncode

    async def close(self, *, grace_seconds: float = 1.0) -> int:
        self.close_calls += 1
        self.exit(-1)
        assert self._returncode is not None
        return self._returncode
