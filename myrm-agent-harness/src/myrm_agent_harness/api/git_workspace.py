"""Public git workspace surface: a worktree per session or task, review reads and delivery of its branch.

[INPUT]
- toolkits.git_workspace (POS: the implementation; this module only names what a host may import)

[OUTPUT]
- add_worktree / attach_branch / remove_worktree / worktree_is_dirty / delete_branch / is_valid_branch_name /
  unused_branch_name / branch_only_commits / head_only_commits / prune_worktrees: linked worktrees and branches
- head_branch / unfinished_operation: HEAD and in-progress git operation probes
- initialize_worktree / SetupSpec / SetupResult: prepare a new worktree
- repository_status / change_diffs / commits_ahead / RepositoryStatus / ChangedFile / FileDiff / ChangeKind: review reads
- commit_all / commit_paths / commit_if_dirty / land_branch / recover_interrupted_landing / merge_lock: commits and sandboxed landing
- resolve_push_target / push_branch / create_pull_request: delivery, with DeliveryError / DeliveryFailure / PushTarget /
  PullRequestResult / CommitResult
- run_git / git_environment / ProcessResult: one hardened command with bounded output, for a host's own read-only git
  needs
- WorktreeCreateError / WorktreeErrorReason / GitIdentity / DEFAULT_IDENTITY / LandingResult / LandingStatus

[POS]
Everything a host needs to give each session or task a worktree of its own and deliver the result. Every command runs
through the hardened git argv; only a delivery a person started opens the network, one transport at a time, with that
person's own credentials. The host owns where worktrees live, who may deliver and what to tell the user.
"""

from myrm_agent_harness.toolkits.git_workspace import (
    DEFAULT_IDENTITY,
    ChangedFile,
    ChangeKind,
    CommitResult,
    DeliveryError,
    DeliveryFailure,
    FileDiff,
    GitIdentity,
    LandingResult,
    LandingStatus,
    ProcessResult,
    PullRequestResult,
    PushTarget,
    RepositoryStatus,
    SetupResult,
    SetupSpec,
    WorktreeCreateError,
    WorktreeErrorReason,
    add_worktree,
    attach_branch,
    branch_only_commits,
    change_diffs,
    commit_all,
    commit_if_dirty,
    commit_paths,
    commits_ahead,
    create_pull_request,
    delete_branch,
    git_environment,
    head_branch,
    head_only_commits,
    initialize_worktree,
    is_valid_branch_name,
    land_branch,
    merge_lock,
    prune_worktrees,
    push_branch,
    recover_interrupted_landing,
    remove_worktree,
    repository_status,
    resolve_push_target,
    run_git,
    unfinished_operation,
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
