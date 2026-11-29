"""What an agent has saved of its own conversations: the contract a source of saved sessions keeps.

[INPUT]
- .types::TranscriptParseResult

[OUTPUT]
- title_of: the first line of a prompt, on one line, cut to the length of a title
- SessionSummary: one saved conversation, as much as a list can say about it cheaply
- SessionPage: a slice of the list and where the next one starts
- SessionSource: lists the conversations an agent keeps and reads one of them as canonical turns
- SessionSourceError, SessionSourceErrorCode: why a source could not answer
- DEFAULT_PAGE_SIZE, MAX_PAGE_SIZE: how many sessions a page holds

[POS]
runtime/context/transcripts/sessions.py
The shared face of the sources of saved sessions (Claude Code's project folders, Codex's thread store). A source is read-only
and never starts a conversation; the id it lists is the one the agent itself resumes the conversation by.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import ClassVar, Protocol

from .types import TranscriptParseResult

DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 200
_TITLE_CHARS = 80


def title_of(prompt: str) -> str:
    """The first line of ``prompt`` that has words in it, on one line, cut to the length a title has."""
    first = next((line for line in prompt.splitlines() if line.strip()), "")
    return " ".join(first.split())[:_TITLE_CHARS]


class SessionSourceErrorCode(StrEnum):
    """Why a source could not answer."""

    NOT_FOUND = "not_found"
    INVALID_CURSOR = "invalid_cursor"
    # The agent does not keep conversations a host can list or read (it did not say it does).
    UNSUPPORTED = "unsupported"
    UNAVAILABLE = "unavailable"
    # The conversation is bigger than a host reads in one piece.
    TOO_LARGE = "too_large"


class SessionSourceError(Exception):
    """A source could not answer; ``code`` says what the caller can do about it."""

    def __init__(self, code: SessionSourceErrorCode, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True, slots=True)
class SessionSummary:
    """One saved conversation."""

    # The id the agent resumes the conversation by.
    session_id: str
    # The first line of the first prompt, or the name the agent gave the conversation; empty when it has neither.
    title: str
    # The folder the conversation ran in; None when the agent does not say.
    cwd: str | None
    # Epoch seconds; 0.0 when the agent does not say.
    created_at: float
    updated_at: float


@dataclass(frozen=True, slots=True)
class SessionPage:
    """A slice of a list, most recently used first, and the cursor of the slice after it (None: this was the last)."""

    sessions: tuple[SessionSummary, ...]
    next_cursor: str | None


class SessionSource(Protocol):
    """A place an agent keeps its conversations."""

    # True when the agent answers for one folder at a time, so a host names a folder before it lists or reads anything;
    # False when one list covers every folder.
    needs_folder: ClassVar[bool]

    async def list_sessions(
        self, *, cwd: str | None = None, limit: int = DEFAULT_PAGE_SIZE, cursor: str | None = None
    ) -> SessionPage:
        """A page of the conversations that ran in ``cwd`` (every folder when None), most recently used first.

        Raises:
            SessionSourceError: the cursor is not one this source issued, or the store cannot be read.
        """
        ...

    async def read_session(self, session_id: str, *, cwd: str | None = None) -> TranscriptParseResult:
        """The whole conversation ``session_id`` names.

        ``cwd`` is the folder the list named for it: a source that ``needs_folder`` cannot find one without it, and the
        others ignore it.

        Raises:
            SessionSourceError: there is no such conversation, or the store cannot be read.
        """
        ...
