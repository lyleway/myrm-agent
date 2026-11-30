"""Why a saved session of an external agent could not be listed or brought in.

[INPUT]
- myrm_agent_harness.api::SessionSourceError, SessionSourceErrorCode (POS: why a source of saved sessions could not answer)

[OUTPUT]
- SessionImportFailure: every refusal a client has to tell apart
- SessionImportError: a refusal, with the reason and an English message for logs
- from_source_error: the refusal a source's failure comes to

[POS]
The reasons are the contract with the client, which picks its own wording from them; the message is never shown.
"""

from __future__ import annotations

from enum import StrEnum

from myrm_agent_harness.api import SessionSourceError, SessionSourceErrorCode


class SessionImportFailure(StrEnum):
    """What a client can do about a refused request depends on which of these it is."""

    # The request names an agent this machine does not have configured or cannot read the sessions of.
    AGENT_NOT_FOUND = "agent_not_found"
    # The agent keeps no conversation a host may list or read.
    UNSUPPORTED = "unsupported"
    # The agent answers for one folder at a time and the request named none, or the one it named is not a path.
    FOLDER_REQUIRED = "folder_required"
    INVALID_FOLDER = "invalid_folder"
    SESSION_NOT_FOUND = "session_not_found"
    INVALID_CURSOR = "invalid_cursor"
    # The agent's store could not be read (the CLI did not answer, its files are unreadable).
    SOURCE_UNAVAILABLE = "source_unavailable"
    # A kanban task continues this conversation: a second owner would split it.
    IN_USE_BY_TASK = "in_use_by_task"
    # The conversation holds nothing to show: no prompt and no answer in words.
    EMPTY = "empty"
    # The conversation is bigger than a host reads in one piece.
    TOO_LARGE = "too_large"


class SessionImportError(Exception):
    """A request that cannot be done; ``reason`` says why."""

    def __init__(self, reason: SessionImportFailure, message: str) -> None:
        super().__init__(message)
        self.reason = reason


_FROM_SOURCE: dict[SessionSourceErrorCode, SessionImportFailure] = {
    SessionSourceErrorCode.NOT_FOUND: SessionImportFailure.SESSION_NOT_FOUND,
    SessionSourceErrorCode.INVALID_CURSOR: SessionImportFailure.INVALID_CURSOR,
    SessionSourceErrorCode.UNSUPPORTED: SessionImportFailure.UNSUPPORTED,
    SessionSourceErrorCode.UNAVAILABLE: SessionImportFailure.SOURCE_UNAVAILABLE,
    SessionSourceErrorCode.TOO_LARGE: SessionImportFailure.TOO_LARGE,
}


def from_source_error(exc: SessionSourceError) -> SessionImportError:
    return SessionImportError(_FROM_SOURCE[exc.code], exc.message)
