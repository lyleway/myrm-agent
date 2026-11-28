"""Terminal types: the size of a terminal window and the handle a process on a pseudo terminal is driven through.

[INPUT]
- abc (POS: abstract handle shared by the POSIX and Windows implementations)

[OUTPUT]
- TerminalSize: columns and rows of a terminal window, validated on construction
- Terminal: the handle of a process attached to a pseudo terminal
- TerminalUnavailableError: the host cannot create pseudo terminals
- MAX_TERMINAL_DIMENSION: the largest column or row count a terminal may have

[POS]
Platform-neutral contract of the terminal toolkit. A host drives a shell the way a terminal emulator does: it reads the
bytes the process writes, writes the bytes the user types, resizes the window and closes the terminal, and never sees
whether the pseudo terminal underneath is a POSIX pty or a Windows ConPTY.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass

# Terminal windows are far smaller than this; the bound keeps the value inside the unsigned 16-bit field that a
# POSIX window size ioctl carries, and refuses a hostile size before it reaches the operating system.
MAX_TERMINAL_DIMENSION = 1000


class TerminalUnavailableError(RuntimeError):
    """The host cannot create a pseudo terminal, for example Windows without the ``terminal`` extra installed."""


@dataclass(frozen=True, slots=True)
class TerminalSize:
    """Columns and rows of a terminal window."""

    columns: int = 80
    rows: int = 24

    def __post_init__(self) -> None:
        for name, value in (("columns", self.columns), ("rows", self.rows)):
            if not 1 <= value <= MAX_TERMINAL_DIMENSION:
                raise ValueError(f"Terminal {name} must be between 1 and {MAX_TERMINAL_DIMENSION}, got {value}")


class Terminal(ABC):
    """A process attached to a pseudo terminal.

    The process leads its own session and has the terminal as its controlling terminal, so Ctrl-C reaches the
    foreground job and the shell can do job control. Output is read as raw bytes: a terminal emulator parses the escape
    sequences, this handle does not.
    """

    @property
    @abstractmethod
    def pid(self) -> int:
        """Process id of the terminal's first process."""

    @property
    @abstractmethod
    def returncode(self) -> int | None:
        """Exit code of the first process, or None while it runs."""

    @abstractmethod
    async def read(self) -> bytes:
        """Return the next chunk of output, or ``b""`` once the process has exited and its output is read."""

    @abstractmethod
    async def write(self, data: bytes) -> None:
        """Send bytes to the terminal as keystrokes; raises ``BrokenPipeError`` once the terminal is closed or the
        process has exited."""

    @abstractmethod
    def resize(self, size: TerminalSize) -> None:
        """Resize the window; the foreground job is told through SIGWINCH on POSIX and the console resize on Windows.
        A terminal whose process has ended or that is closed ignores it."""

    @abstractmethod
    async def wait(self) -> int:
        """Wait for the first process to exit and return its exit code. Keep reading the output meanwhile: on some hosts
        a process does not finish exiting before the output it wrote has been read."""

    @abstractmethod
    async def close(self, *, grace_seconds: float = 1.0) -> int:
        """Close the terminal like a terminal window does: hang up the process and the jobs it started, force-kill
        what is left after ``grace_seconds``, release the pseudo terminal and return the exit code. Safe to call more
        than once; output the process had already written stays readable, and what it writes while closing is dropped."""
