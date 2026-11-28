"""Terminal toolkit: run a process on a pseudo terminal and drive it like a terminal emulator does.

[INPUT]
- toolkits.terminal.factory::open_terminal, terminal_supported, DEFAULT_TERM (POS: opens a terminal on the host's pty)
- toolkits.terminal.types::Terminal, TerminalSize, TerminalUnavailableError, MAX_TERMINAL_DIMENSION (POS: contract)

[OUTPUT]
- open_terminal: start a process on a new pseudo terminal
- terminal_supported: whether this host can open terminals
- Terminal: read output, write keystrokes, resize, close
- TerminalSize: columns and rows of the window
- TerminalUnavailableError: the host cannot create pseudo terminals
- DEFAULT_TERM, MAX_TERMINAL_DIMENSION: the terminal type and the largest window dimension

[POS]
Interactive terminals for a host that shows a shell or a vendor's login command in a terminal emulator such as
xterm.js. A POSIX pty and a Windows ConPTY sit behind one contract, so the host never branches on the platform.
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
