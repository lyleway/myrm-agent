"""Git workspace toolkit: worktrees, commits, merges, review reads and delivery for repositories the host did not write.

[INPUT]
- runner (POS: the one place a process starts, hardened and bounded)
- worktree / commit / landing (POS: linked worktrees, commits, sandboxed landing)
- status (POS: read-only state of a working tree and the two sides of every changed file)
- setup (POS: prepare a new worktree: copy untracked files, link shared directories, run the user's command)
- delivery / remote (POS: resolve the push target, push, open a pull request)
- types (POS: the values every module passes around)

[OUTPUT]
- git_environment / run_git / merge_lock / ProcessResult: run one hardened command with bounded output; serialise merges
  into one repository
- is_valid_branch_name / add_worktree / attach_branch / remove_worktree / worktree_is_dirty / delete_branch /
  unused_branch_name / branch_only_commits / head_only_commits / prune_worktrees: linked worktrees and branches
- head_branch / unfinished_operation: HEAD and in-progress git operation probes
- commit_all / commit_paths / commit_if_dirty / identity_settings: stage and commit
- land_branch / recover_interrupted_landing / LandingResult / LandingStatus: sandboxed merge and advance into a target branch
- repository_status / change_diffs / commits_ahead: what a working tree holds against its branch
- initialize_worktree: prepare a new worktree
- resolve_push_target / push_branch / create_pull_request: deliver a branch
- the result and error types of all of the above

[POS]
Everything a host needs to give each session or task a worktree of its own and deliver the result, without the host
owning a line of git. A folder that arrives with its ``.git`` directory can name programs and hosts, so every command
runs through ``core.security.safe_git``; only a delivery the user started opens the network, one transport at a time,
with that user's own credentials. The host decides where worktrees live, who may deliver and what it tells the user.
"""

from .commit import commit_all, commit_if_dirty, commit_paths, identity_settings
from .delivery import create_pull_request, push_branch, resolve_push_target
from .landing import LandingResult, LandingStatus, land_branch, recover_interrupted_landing
from .operations import head_branch, unfinished_operation
from .runner import git_environment, merge_lock, run_git
from .setup import initialize_worktree
from .status import change_diffs, commits_ahead, repository_status
from .types import (
    DEFAULT_IDENTITY,
    ChangedFile,
    ChangeKind,
    CommitResult,
    DeliveryError,
    DeliveryFailure,
    FileDiff,
    GitIdentity,
    ProcessResult,
    PullRequestResult,
    PushTarget,
    RepositoryStatus,
    SetupResult,
    SetupSpec,
    WorktreeCreateError,
    WorktreeErrorReason,
)
from .worktree import (
    add_worktree,
    attach_branch,
    branch_only_commits,
    delete_branch,
    head_only_commits,
    is_valid_branch_name,
    prune_worktrees,
    remove_worktree,
    unused_branch_name,
    worktree_is_dirty,
)

__all__ = [
    "ChangeKind",
    "ChangedFile",
    "CommitResult",
    "DEFAULT_IDENTITY",
    "DeliveryError",
    "DeliveryFailure",
    "FileDiff",
    "GitIdentity",
    "LandingResult",
    "LandingStatus",
    "ProcessResult",
    "PullRequestResult",
    "PushTarget",
    "RepositoryStatus",
    "SetupResult",
    "SetupSpec",
    "WorktreeCreateError",
    "WorktreeErrorReason",
    "add_worktree",
    "attach_branch",
    "branch_only_commits",
    "change_diffs",
    "commit_all",
    "commit_if_dirty",
    "commit_paths",
    "commits_ahead",
    "create_pull_request",
    "delete_branch",
    "git_environment",
    "head_branch",
    "head_only_commits",
    "identity_settings",
    "initialize_worktree",
    "is_valid_branch_name",
    "land_branch",
    "merge_lock",
    "prune_worktrees",
    "push_branch",
    "recover_interrupted_landing",
    "remove_worktree",
    "repository_status",
    "resolve_push_target",
    "run_git",
    "unfinished_operation",
    "unused_branch_name",
    "worktree_is_dirty",
]
