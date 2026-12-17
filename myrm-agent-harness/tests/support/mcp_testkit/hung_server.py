"""A stdio server that spawns and then never answers: the startup stall of a hung MCP server, and its recovery.

[INPUT]
- myrm_agent_harness.toolkits.mcp.config::MCPConfig (POS: the per-server configuration the pool starts a session from)
- tests.support.marked_processes::process_alive, kill_marked (POS: find and remove external processes by a marker in their command line)

[OUTPUT]
- HungServer: its config (a connect limit of one second), how many processes it was started as, and whether one of
  them is still running; with ``recovers_after`` it answers from the start after that many on, as a server with one
  ``ping`` tool

[POS]
Harness pytest-only helper for tests of what a startup that never completes costs and leaves behind, and of what the
pool does once the server is healthy again. The server needs only the interpreter and holds its pipes open without
speaking MCP, so every start of it is a real process the pool has to wait for and stop.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from myrm_agent_harness.toolkits.mcp.config import MCPConfig
from tests.support.marked_processes import kill_marked, process_alive

# Appends one line per start. A start numbered past ``recovers_after`` (-1: never) is a real MCP server with a ``ping``
# tool; an earlier one waits for as long as the test process that started it lives: it ignores the end of its stdin,
# so only a signal stops it, and a test run that was killed without stopping it takes it along within a poll instead of
# leaving it behind. The hour is the bound for a parent that is not the one named.
_SOURCE = """
import os
import sys
import time

parent = int(sys.argv[2])
recovers_after = int(sys.argv[3])
with open(sys.argv[1], "a") as starts:
    starts.write("started\\n")
with open(sys.argv[1]) as starts:
    start_number = len(starts.read().split())

if 0 <= recovers_after < start_number:
    from mcp.server.mcpserver import MCPServer

    server = MCPServer(sys.argv[4])

    @server.tool()
    def ping() -> str:
        return "pong"

    server.run(transport="stdio")
else:
    deadline = time.monotonic() + 3600
    while os.getppid() == parent and time.monotonic() < deadline:
        time.sleep(0.2)
"""


class HungServer:
    """A stdio MCP server that never speaks MCP, or only from a later start on; its script path finds its processes."""

    def __init__(
        self,
        directory: Path,
        *,
        name: str = "hung",
        connect_timeout: float = 1.0,
        recovers_after: int | None = None,
    ) -> None:
        self._script = directory / f"{name}.py"
        self._script.write_text(_SOURCE, encoding="utf-8")
        self._starts = directory / f"{name}.starts"
        self.config = MCPConfig(
            name=name,
            type="stdio",
            command=sys.executable,
            args=[
                str(self._script),
                str(self._starts),
                str(os.getpid()),
                str(-1 if recovers_after is None else recovers_after),
                name,
            ],
            connect_timeout=connect_timeout,
        )

    @property
    def spawned(self) -> int:
        """How many processes the server has been started as."""
        return len(self._starts.read_text().split()) if self._starts.exists() else 0

    def running(self) -> bool:
        """Whether a process started from the server's script is still alive."""
        return process_alive(str(self._script))

    def kill(self) -> None:
        """Remove what a failed test left running."""
        kill_marked(str(self._script))
