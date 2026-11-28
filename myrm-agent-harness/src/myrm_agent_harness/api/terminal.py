"""Public terminal surface: run a shell or a vendor's login command on a pseudo terminal and drive it from an emulator.

[INPUT]
- toolkits.terminal.factory::open_terminal, terminal_supported, DEFAULT_TERM (POS: opens a terminal on the host's pty)
- toolkits.terminal.types::Terminal, TerminalSize, TerminalUnavailableError, MAX_TERMINAL_DIMENSION (POS: contract)

[OUTPUT]
- open_terminal: start a process on a new pseudo terminal
- terminal_supported: whether this host can open terminals
- Terminal: read output, write keystrokes, resize, close
- TerminalSize: columns and rows of the window
- TerminalUnavailableError: the host cannot create pseudo terminals
- DEFAULT_TERM, MAX_TERMINAL_DIMENSION: the terminal type a process is told it runs on and the largest window dimension

[POS]
Everything a host needs to put a real terminal in front of its user, and nothing else: the host owns who may open one,
where it starts and what it inherits; the toolkit owns the pty, the controlling terminal, the window size and the
cleanup of the process tree.
"""

from myrm_agent_harness.toolkits.terminal.factory import DEFAULT_TERM, open_terminal, terminal_supported
from myrm_agent_harness.toolkits.terminal.types import (
    MAX_TERMINAL_DIMENSION,
    Terminal,
    TerminalSize,
    TerminalUnavailableError,
)

__all__ = [
    "DEFAULT_TERM",
    "MAX_TERMINAL_DIMENSION",
    "Terminal",
    "TerminalSize",
    "TerminalUnavailableError",
    "open_terminal",
    "terminal_supported",
]
