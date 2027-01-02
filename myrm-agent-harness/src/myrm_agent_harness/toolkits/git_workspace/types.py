"""The values the git workspace toolkit passes between its modules and to its host.

[INPUT]
- (none: leaf module)

[OUTPUT]
- ProcessResult: a finished process, with whether its output was cut at the cap
- WorktreeErrorReason / WorktreeCreateError: why a worktree could not be created
- GitIdentity: author name and email used when a repository has none of its own
- ChangeKind / ChangedFile / FileDiff / RepositoryStatus: what a working tree holds that its branch does not
- CommitResult / PushTarget / PullRequestResult: what a delivery step reports
- DeliveryFailure / DeliveryError: why a delivery step refused or failed, as a reason a host can map to its own message
- SetupSpec / SetupResult: what to prepare in a new worktree and what came of it

[POS]
Leaf of ``toolkits.git_workspace``; no import from its siblings. Every failure a host has to tell apart is an enum
member, never a message to parse.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from enum import StrEnum


class ProcessResult(subprocess.CompletedProcess[str]):
    """A finished process. ``truncated`` says it wrote more than the cap and only the first part is kept here."""

    def __init__(self, args: list[str], returncode: int, stdout: str, stderr: str, *, truncated: bool = False) -> None:
        super().__init__(args, returncode, stdout, stderr)
        self.truncated = truncated


class WorktreeErrorReason(StrEnum):
    BRANCH_EXISTS = "branch-exists"
    ALREADY_CHECKED_OUT = "already-checked-out"
    PATH_EXISTS = "path-exists"
    NOT_GIT_REPO = "not-git-repo"
    UNSAFE_REPOSITORY = "unsafe-repository"
    ERROR = "error"


@dataclass(frozen=True, slots=True)
class WorktreeCreateError:
    reason: WorktreeErrorReason
    message: str = ""


@dataclass(frozen=True, slots=True)
class GitIdentity:
    name: str
    email: str


DEFAULT_IDENTITY = GitIdentity(name="Agent", email="agent@localhost")


class ChangeKind(StrEnum):
    ADDED = "added"
    MODIFIED = "modified"
    DELETED = "deleted"
    RENAMED = "renamed"
    UNTRACKED = "untracked"
    CONFLICTED = "conflicted"


@dataclass(frozen=True, slots=True)
class ChangedFile:
    path: str
    kind: ChangeKind
    original_path: str | None = None


@dataclass(frozen=True, slots=True)
class FileDiff:
    """One changed file as text before and after. ``original`` is ``None`` for a file that did not exist before and
    ``current`` for one that is gone; both are ``None`` when the file is binary or ``truncated`` (too large)."""

    path: str
    kind: ChangeKind
    original: str | None
    current: str | None
    binary: bool
    truncated: bool
    additions: int
    deletions: int


@dataclass(frozen=True, slots=True)
class RepositoryStatus:
    """A working tree against its branch. ``branch`` is ``None`` on a detached HEAD, ``head`` is ``None`` before the
    first commit, ``ahead`` and ``behind`` count against the upstream when there is one."""

    root: str
    branch: str | None
    head: str | None
    upstream: str | None
    ahead: int
    behind: int
    files: tuple[ChangedFile, ...]
    truncated: bool

    @property
    def dirty(self) -> bool:
        return bool(self.files)


@dataclass(frozen=True, slots=True)
class CommitResult:
    sha: str
    files: int


@dataclass(frozen=True, slots=True)
class PushTarget:
    """Where a push of the current branch would go: what a person is shown before they agree to it."""

    remote: str
    url: str
    web_url: str | None


class DeliveryFailure(StrEnum):
    NOTHING_TO_COMMIT = "nothing-to-commit"
    EMPTY_MESSAGE = "empty-message"
    INVALID_BRANCH = "invalid-branch"
    DETACHED_HEAD = "detached-head"
    UNFINISHED_OPERATION = "unfinished-operation"
    NO_REMOTE = "no-remote"
    UNSUPPORTED_REMOTE = "unsupported-remote"
    LFS_UNSUPPORTED = "lfs-unsupported"
    REMOTE_CHANGED = "remote-changed"
    AUTH_REQUIRED = "auth-required"
    REJECTED = "rejected"
    NETWORK = "network"
    TIMEOUT = "timeout"
    UNSAFE_REPOSITORY = "unsafe-repository"
    GH_MISSING = "gh-missing"
    GH_UNAUTHENTICATED = "gh-unauthenticated"
    PR_EXISTS = "pr-exists"
    ERROR = "error"


# How much of what git printed a ``DeliveryError`` carries: enough to read, not a page of output.
MESSAGE_CHARS = 300


class DeliveryError(Exception):
    def __init__(self, reason: DeliveryFailure, message: str = "") -> None:
        super().__init__(message or reason.value)
        self.reason = reason
        self.message = message


@dataclass(frozen=True, slots=True)
class PullRequestResult:
    """``url`` is set when a pull request exists. Otherwise ``reason`` says why none was opened (the push already
    succeeded) and ``compare_url`` is where a person can open one by hand, when the remote is a known host."""

    url: str | None
    compare_url: str | None = None
    reason: DeliveryFailure | None = None


@dataclass(frozen=True, slots=True)
class SetupSpec:
    """What a new worktree needs before work starts. ``copy`` and ``link`` are paths relative to the source
    repository; ``command`` is a shell command line the *host's user* wrote, never one read from the repository."""

    copy: tuple[str, ...] = ()
    link: tuple[str, ...] = ()
    command: str | None = None
    timeout: float = 600.0


@dataclass(frozen=True, slots=True)
class SetupResult:
    copied: tuple[str, ...]
    linked: tuple[str, ...]
    skipped: tuple[str, ...]
    command_ok: bool | None
    output_tail: str
