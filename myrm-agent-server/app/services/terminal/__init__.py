"""Terminals the server keeps open for its users: a shell in a workspace, or the login of an agent's CLI.

[INPUT]
- .availability::Unavailable, terminal_unavailable (POS: whether a terminal can be offered at all)
- .errors::LaunchFailure, TerminalError, TerminalLaunchError, TerminalLimitError, TerminalNotFoundError (POS: failures)
- .launch::Launch, login_launch, shell_launch (POS: what a terminal runs)
- .manager::TerminalManager, close_all_terminals, terminal_manager (POS: the registry of open terminals)
- .session::SessionInfo, SessionKind, TerminalSession (POS: one terminal with its watchers)

[OUTPUT]
- The names above, as the package's surface.

[POS]
Business layer of the terminal API: what to run and where, who owns which terminal, how long it is kept.
"""

from app.services.terminal.availability import Unavailable, terminal_unavailable
from app.services.terminal.errors import (
    LaunchFailure,
    TerminalError,
    TerminalLaunchError,
    TerminalLimitError,
    TerminalNotFoundError,
)
from app.services.terminal.launch import Launch, login_launch, shell_launch
from app.services.terminal.manager import TerminalManager, close_all_terminals, terminal_manager
from app.services.terminal.session import SessionInfo, SessionKind, TerminalSession

__all__ = [
    "LaunchFailure",
    "Launch",
    "SessionInfo",
    "SessionKind",
    "TerminalError",
    "TerminalLaunchError",
    "TerminalLimitError",
    "TerminalManager",
    "TerminalNotFoundError",
    "TerminalSession",
    "Unavailable",
    "close_all_terminals",
    "login_launch",
    "shell_launch",
    "terminal_manager",
    "terminal_unavailable",
]
