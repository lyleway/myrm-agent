# git_workspace/

## Overview
Everything a host needs to give each session or task a git worktree of its own and to deliver the result, for repositories the host did not write: linked worktrees and the branches they carry, commits, merges, a read-only view of what a working tree changed, the preparation of a new worktree, and the delivery of a branch (the push target a person confirms, the push, a pull request). The host decides where worktrees live, who may deliver and what it tells the user; the toolkit owns the git commands, their hardening and their limits. A folder that arrives with its `.git` directory can name programs git runs and hosts it reaches, so every command goes through `core.security.safe_git`.

Public surface for hosts that embed the harness: `myrm_agent_harness.api.git_workspace`.

## File & Submodule Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| __init__.py | Package | Re-exports the public functions and the value types of the modules below. `run_git_network` and `run_process` are not exported: only this package starts a process that may reach a remote. | ✅ |
| types.py | Core | The values the modules pass around and a host reads: `ProcessResult` (a finished process, with whether its output was cut), `WorktreeCreateError` with its `WorktreeErrorReason`, `GitIdentity`, `ChangedFile` / `FileDiff` / `RepositoryStatus`, `CommitResult`, `PushTarget`, `PullRequestResult`, `DeliveryError` with its `DeliveryFailure`, `SetupSpec` / `SetupResult`. Every failure a host has to tell apart is an enum member, never a message to parse. Leaf module. | ✅ |
| runner.py | Core | The one place a process starts: `run_git` (offline, through the hardened argv), `run_git_network` (the transports the caller names), `run_process` (a `gh` or a setup command); stdin is closed, the child leads a session, a timeout or a cancel ends the whole group, and each pipe is kept up to a cap (`ProcessResult.truncated` says when more was written); `delivery_errors` (a timeout or a refused repository inside a delivery step is the `DeliveryError` to report); `git_environment` (C locale, no prompt of any kind) and `merge_lock` (one lock per repository, by real path). | ✅ |
| worktree.py | Core | `add_worktree` (a new linked worktree on a new or reset branch, optionally keeping a directory out of the repository's status, with a time limit the host sets), `remove_worktree`, `worktree_is_dirty` (fail-closed), `delete_branch` (force, or refusing a branch that never reached the current one), `unused_branch_name` (a name no local branch has or lies under, so a new worktree never resets somebody's commits), `is_valid_branch_name` (git's ref-name rules, and no leading `-`), `classify_git_error`, `add_exclude_pattern`. | ✅ |
| commit.py | Core | `commit_all` (stage everything, commit, report the commit; `None` when there was nothing), `commit_if_dirty`, `identity_settings` (an author for a repository that has none, never over a configured one). | ✅ |
| merge.py | Core | `merge_branch` (`--no-ff`, rolled back on any failure so no `MERGE_HEAD` is left behind), `conflict_files`, `abort_merge`. | ✅ |
| status.py | Core | `repository_status` (branch, head, upstream, ahead and behind, changed files from `status --porcelain=v2 -z`), `commits_ahead` (how many commits one revision has that another lacks, `None` when git cannot tell) and `change_diffs` (the text of both sides of every changed file against a base, untracked included, binary and over-size files flagged). Read-only, bounded in files and bytes (a listing cut by the output cap loses whole entries only and says so), never follows a symlink out of the worktree. | ✅ |
| setup.py | Core | `initialize_worktree`: copy untracked files by glob, link shared directories, run the user's setup command; every planted path is kept out of `git status`. A command's output is reported as the last 4000 characters of what each pipe wrote within its first MiB. | ✅ |
| remote.py | Core | Pure functions on a remote URL: which transport it needs (a host that ssh would read as an option is refused), the URL without its credentials, the page of the remote and the link that opens a pull request by hand on GitHub, GitLab and Bitbucket. | ✅ |
| delivery.py | Core | `resolve_push_target` (what a push would reach, for a person to confirm), `push_branch` (never forces, refuses a target that changed since it was shown), `create_pull_request` (`gh` when it is installed and signed in, otherwise the link). | ✅ |

## Architecture

```
host (server task runner, session worktrees, a review screen)
  ├─ add_worktree / remove_worktree / worktree_is_dirty / delete_branch      ┐
  ├─ commit_all / commit_if_dirty / merge_branch                             │ offline: run_git
  ├─ repository_status / change_diffs                                        │   └─ hardened_git_argv (safe_git)
  ├─ initialize_worktree ── copy / link / command ── run_process             ┘
  └─ resolve_push_target ─► push_branch ─► create_pull_request               network: run_git_network
                                                                               └─ hardened_git_argv(transports=[the one the remote needs])
                                                                             gh:  run_process, environment carries the hardened -c pairs
```

## Key Design Decisions

1. **No command trusts the repository.** Every git command is built by `hardened_git_argv`, so a hook, a filter, a merge driver, `core.fsmonitor`, an external diff, a signing program or a credential helper the repository names does not run, and a layout that aims git at another repository is refused with `GitHardeningError`. Repositories that name marker-writing programs are run through the dirty check, the status and diff reads, worktree creation in a partial clone, branch deletion, merges and commits (`tests/toolkits/git_workspace/test_hostile_repo.py`, `test_commit_merge.py`), each beside the plain command as the control that proves the marker would show.
2. **The network opens only for a delivery a person started, one transport at a time.** `hardened_git_argv(transports=...)` opens the transports it names (`https`, `ssh`, `file`; `http`, `git` and `ext` can never be opened) and puts back, from the user's `system` and `global` configuration only, the credential helpers and the ssh command; the repository's own helpers, URL-scoped helpers, ssh command and hooks stay blank (`tests/core/security/safe_git/test_network_profile.py`). A push to `http://` is refused because the credential would travel in clear text. The host shows `resolve_push_target` first, and `push_branch(expected_url=...)` refuses with `REMOTE_CHANGED` when the remote was changed in between, so a person confirms what is actually reached.
3. **A push never forces and never runs a hook.** A rejected push stays `REJECTED`; the upstream is set so the next push needs no arguments. `git push` runs under the hardened argv, so a `pre-push` hook of the repository does not run.
4. **`gh` inherits the hardening through its environment.** `gh` starts `git` inside the repository, so `create_pull_request` hands it the hardened `-c` pairs as `GIT_CONFIG_PARAMETERS` and the no-prompt variables; a repository that names `core.fsmonitor` cannot run it through `gh` either (`test_delivery.py` runs a real `git status` from a stand-in `gh` and observes that the marker stays silent, with the same call without the environment as the control). Every argument is attached to its flag (`--title=...`), so a title or body can never become an option. Without `gh`, or without a login, the result carries the link that opens the pull request by hand; a remote on a local path has neither.
5. **A process never waits for a person, never outlives its caller and never grows the host's memory.** stdin is closed, the child leads its own session and every prompt is switched off (`GIT_TERMINAL_PROMPT=0`, `GCM_INTERACTIVE=never`, `GIT_ASKPASS=`, `SSH_ASKPASS_REQUIRE=never`); a timeout or a cancelled task ends the whole group, so a grandchild that holds the pipes open does not keep the caller waiting. Each pipe is read through `communicate_bounded` and kept up to a cap: a repository with millions of untracked files or a setup command that prints without end ends at its deadline with the first part of its output, and a status or diff listing that was cut is parsed up to its last whole record and flagged (`tests/toolkits/git_workspace/test_runner.py`, `test_status.py`, `test_delivery.py`).
6. **A check that cannot be answered is not a pass.** `worktree_is_dirty` returns `True` when git fails or cannot be started, because the answer decides whether a worktree is removed with its edits. A status or diff read that is cut says so (`truncated`, `more`) instead of looking complete. In the same spirit a delivery step never leaks the process layer: a timeout is `DeliveryFailure.TIMEOUT` and a repository git cannot be run in safely is `UNSAFE_REPOSITORY`, so a host maps one enum instead of catching exceptions.
7. **A worktree gets only what its user asked for, and nothing it plants can be committed by accident.** `initialize_worktree` accepts paths relative to the source repository only, refuses `.git`, `..` and absolute paths, never overwrites, never follows a symlink out of the source, caps matches and file size, and adds every planted path to the repository's `info/exclude` unless the repository already ignores it, so a later `add -A` cannot commit a copied `.env`. The command is the host's user's own line, never one read from the repository: a repository that could name it would run code the moment a worktree is created.
8. **Review reads change nothing.** `repository_status` and `change_diffs` only read; the two sides of a file come from `cat-file` and from the work tree without following links, binary and over-size files are reported by size only.
9. **The host's identity is a parameter.** Nothing here names a product: the author a repository lacks, the directory a worktree lives in, the excluded directory name and the setup command all come from the caller.

## Tests

- `tests/toolkits/git_workspace/test_runner.py` — the group kill of a grandchild and a descendant that left the group (it cannot keep the caller waiting), the output cap on either pipe and a process that never stops writing, no stdin (even when the caller's own stdin is an open pipe), a non-UTF-8 answer, the C locale and no prompt, per-call environment, per-repository lock, the delivery-error mapping
- `tests/toolkits/git_workspace/test_worktree.py` — the branch-name tables checked against the real `git check-ref-format`, isolation of a worktree, exclusion, checked-out and existing-path errors, option-like names, fail-closed dirty check, `delete_branch` semantics
- `tests/toolkits/git_workspace/test_hostile_repo.py` — repositories that name `core.fsmonitor`, a merge driver, a `reference-transaction` hook, a partial clone's upload-pack or an `includeIf`, through the dirty check, the status and diff reads, merges, branch deletion and worktree creation
- `tests/toolkits/git_workspace/test_commit_merge.py`, `test_status.py`, `test_setup.py` — commits with and without an author (and as a reason when git cannot be run safely or runs out of time), merges that land, conflict and are rolled back, every status form, listings cut by the output cap, diffs of binary, over-size and linked files, the setup rules one by one
- `tests/toolkits/git_workspace/test_remote.py`, `test_delivery.py` — the URL forms a push may and may not use (hosts that ssh would read as an option included); a push to a local bare remote, a moved remote, a rejected push, a refused login, an unreachable host, a timeout, a pull request through a stand-in `gh`, and the hardening `gh` inherits
- `tests/core/security/safe_git/test_network_profile.py` — what the network profile opens and what it keeps closed

## Key Dependencies

- `core.security.safe_git` (POS: the hardened argv, the no-prompt environment and the network profile)
- `core.security.bounded_communicate` (POS: keep the first bytes of each pipe, read and drop the rest)
- `utils.os_compat` (POS: a child in a process group of its own, and ending that group)
- `git` on PATH; `gh` optional (a pull request without it is a link)
