"""Why a terminal could not be opened, found or kept.

[INPUT]
- enum (POS: names the reason a launch failed, so the API layer picks the status code and no layer parses a message)

[OUTPUT]
- TerminalError: base of the errors of the terminal service
- TerminalNotFoundError: the user has no terminal with that id
- TerminalLimitError: the user, or the server, has as many terminals open as it allows
- LaunchFailure: the reasons a terminal's command, directory or account cannot be resolved
- TerminalLaunchError: a terminal could not be launched, with the reason

[POS]
The failure vocabulary of the terminal service. Messages are English and safe to show; the API layer maps each class and
reason to a status code.
"""

from __future__ import annotations

from enum import StrEnum


class TerminalError(Exception):
    """Base of the errors of the terminal service."""


class TerminalNotFoundError(TerminalError):
    """The user has no terminal with the given id (another user's terminal is the same as none)."""


class TerminalLimitError(TerminalError):
    """The user or the server has as many terminals open as it allows."""


class LaunchFailure(StrEnum):
    """Why a terminal's command, directory or account cannot be resolved."""

    WORKSPACE_MISSING = "workspace_missing"
    UNKNOWN_BACKEND = "unknown_backend"
    NOT_ALLOWED = "not_allowed"
    NOT_INSTALLED = "not_installed"
    BAD_ACCOUNT = "bad_account"
    UNUSABLE = "unusable"


class TerminalLaunchError(TerminalError):
    """A terminal could not be launched; ``reason`` says why."""

    def __init__(self, reason: LaunchFailure, message: str) -> None:
        super().__init__(message)
        self.reason = reason
