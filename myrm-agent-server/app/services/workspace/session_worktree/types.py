"""The values the session worktree service hands to its callers.

[INPUT]
- app.database.dto::ChatWorktreeDTO (POS: one stored copy)
- myrm_agent_harness.api.git_workspace::ChangedFile, SetupResult (POS: what a copy holds, what its setup did)

[OUTPUT]
- SessionWorktreeFailure / SessionWorktreeError: why an operation refused, as a machine code
- SkipReason / SkippedRoot: a folder of the chat that got no copy, and why
- WorktreeState: one copy as it is on disk now
- IsolationResult: what isolating a chat did
- RemovalResult: what removing a copy left behind

[POS]
Leaf of ``session_worktree``. Every refusal a client has to tell apart is an enum member, never a message to parse.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum

from myrm_agent_harness.api.git_workspace import ChangedFile, SetupResult

from app.database.dto import ChatWorktreeDTO


class SessionWorktreeFailure(StrEnum):
    CHAT_NOT_FOUND = "chat-not-found"
    CHAT_BUSY = "chat-busy"
    INCOGNITO_CHAT = "incognito-chat"
    NOT_FOUND = "worktree-not-found"
    DIRECTORY_MISSING = "directory-missing"
    UNREADABLE = "unreadable"
    UNDELIVERED_WORK = "undelivered-work"
    REMOVE_FAILED = "remove-failed"
    FORK_NOT_ISOLATED = "fork-not-isolated"


class SessionWorktreeError(Exception):
    """An operation the service refused. ``files`` says how many uncommitted files a refused removal would have lost."""

    def __init__(self, reason: SessionWorktreeFailure, message: str = "", *, files: int = 0) -> None:
        super().__init__(message or reason.value)
        self.reason = reason
        self.message = message
        self.files = files


class SkipReason(StrEnum):
    NOT_A_REPOSITORY = "not-a-repository"
    NO_COMMITS = "no-commits"
    CREATE_FAILED = "create-failed"


@dataclass(frozen=True, slots=True)
class SkippedRoot:
    """A folder of the chat that has no copy: the agent keeps working in the folder itself."""

    root: str
    reason: SkipReason
    message: str = ""


@dataclass(frozen=True, slots=True)
class WorktreeState:
    """A stored copy as it is on disk now. ``present`` is false when its directory is gone; ``readable`` is false when git
    could not read it, and then nothing below is known. ``commits`` counts the commits made since the copy began."""

    record: ChatWorktreeDTO
    present: bool
    readable: bool
    head: str | None = None
    upstream: str | None = None
    ahead: int = 0
    behind: int = 0
    commits: int | None = None
    files: tuple[ChangedFile, ...] = ()
    files_truncated: bool = False


@dataclass(frozen=True, slots=True)
class IsolationResult:
    """What isolating a chat did. ``created`` names the copies made now (the others already existed), ``skipped`` the
    folders that got none, ``uncommitted_in_source`` how many uncommitted files each repository's own folder holds that
    the new copy does not (the copy starts from the last commit), and ``setup`` what preparing each new copy did."""

    worktrees: tuple[ChatWorktreeDTO, ...]
    created: tuple[str, ...] = ()
    skipped: tuple[SkippedRoot, ...] = ()
    uncommitted_in_source: dict[str, int] = field(default_factory=dict)
    setup: dict[str, SetupResult] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class RemovalResult:
    """What removing a copy left behind: the branch stays in the repository, with ``kept_commits`` commits no other branch
    has, when it holds any (``kept_branch`` is ``None`` when the branch went too)."""

    kept_branch: str | None
    kept_commits: int
