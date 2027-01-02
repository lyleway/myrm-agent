# app/services/workspace/session_worktree/

## Overview
A chat that works on code works in a git worktree of its own for each repository it touches, so two chats (or a chat and the user) never write one directory. The package cuts the copies, points the chat's folders at them, reads what each copy changed, delivers it (commit, push, pull request) and takes the copies away again. Git itself is the harness toolkit `toolkits/git_workspace` (hardened command runner, worktrees, status, delivery); this package is the business half: which copies a chat has, where they live, who may deliver them, and what a chat deletion does to them.

```
isolate_chat ─► records (chat_worktrees) ─► git worktree add ─► repoint chat (workspace_dir, access roots)
                                                              └─ prepare: copy files, link directories, run the user's command

list_states / diff_of  ─► read a copy          commit_changes / push_changes / open_pull_request ─► deliver
remove_copy (user)  ·  dispose_chat_worktrees (chat deleted)  ·  sweep_orphans (start)  ─► remove
isolate_forked_chat ─► the branch of a conversation gets copies of its own
```

Design decisions:
1. **Every copy lives under one directory the host owns** (`<harness_dir>/session-worktrees/<chat>/<repo>-<hash>`), never in the repository or the user's folder, so deleting a copy needs no rule about which folders the app may delete: anything below the root is its own. A record that points elsewhere is never acted on.
2. **A copy starts from the last commit.** Edits an uncommitted folder holds are not carried; the result counts them per repository so the person is told.
3. **A record is stored before its directory is made and the chat row is rewritten last.** An interrupted run leaves records that removal and teardown know how to clean, never a chat pointing at a directory nothing tracks. The chat's folders and the list of its copies change in one transaction.
4. **A copy that lost its `.git` file is never taken for the repository around it.** Git then reads the folders above (a home directory kept in git); `guard.py` is asked before every step that treats the copy as a repository, so nothing commits, pushes, diffs or deletes "in the copy" on another repository.
5. **No removal loses work silently.** The user's removal refuses a copy with uncommitted files unless they chose to discard them (and says how many). A deleted chat's uncommitted files are committed to its branch first; a copy that cannot be saved is kept and tried again by the next start's sweep. The branch goes only when no commit would be lost with it.
6. **One change at a time per chat, and no turn running.** `lock.py` serialises isolating, delivering and removing the copies of one chat; `hold.py` keeps a turn from starting while the folders change and refuses (busy) when one is running.
7. **Delivery is a person's decision, never an agent tool.** Commit, push and pull request run from the panel after the person was shown what happens; a push needs the url `push-target` showed and a remote that points elsewhere by then is refused. Pushing uses the user's own git account and `gh` login, so the gate (`gate.py`) opens it only on the user's own machine and to a connection the server trusts with the agent's own shell tools. The setup command is a shell line of the user's and follows the same rule; it is read only from the user's settings, never from a repository.
8. **A fork of a conversation that works in copies works in copies of its own**, cut from what its parent has committed in each; only the folders the fork holds get one (a fork does not inherit its parent's extra folders). One that cannot get all of them is refused and discarded by the caller. An acceptance verifier is the exception: it audits what the parent produced and keeps looking at the parent's copy.

## File & Submodule Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| `__init__.py` | Package | Docstring only; callers import the module they need. | — |
| `types.py` | Core | `SessionWorktreeFailure` / `SessionWorktreeError` (every refusal a client tells apart is an enum member), `SkippedRoot` / `SkipReason`, `WorktreeState`, `IsolationResult`, `RemovalResult`. | — |
| `paths.py` | Core | Where copies live (`worktrees_root`, `worktree_path_for`), `is_session_worktree_path`, `is_within`, `preferred_branch`, `remap` (a path moved from below one folder to the same place below another), `first_of_each_path` (access roots with a repeated path listed once). Pure path rules. | — |
| `store.py` | Core | The only module that touches the database: records of a chat's copies, the guards for a copy a request names, `orphaned_chat_ids`, and `repoint_chat` (move the chat's folders and drop a record in one transaction). | ✅ |
| `lock.py` | Core | `chat_lock`: one lock per chat, held only while something changes its copies. | — |
| `hold.py` | Core | `hold_chat_folders`: keeps a turn from starting in the chat while its folders change; a chat with a turn running is refused as busy. | ✅ |
| `guard.py` | Core | `is_own_repository` / `is_own_status` / `require_own_repository`: whether git reads a copy as a repository rooted at the copy itself. | ✅ |
| `settings.py` | Core | The user's setup of a new copy (files to copy, directories to link, a command) as stored under one config key; `to_spec` leaves the command out for a connection that may not run it. | ✅ |
| `gate.py` | Core | `delivery_unavailable` / `setup_command_unavailable`: why an action beyond the host is refused to a connection (the deployment, or a remote one), or `None`. | ✅ |
| `isolate.py` | Core | `isolate_chat`: copies of every repository the chat works in (working directory first, then writable roots), idempotent, prepared, the chat repointed; `inherit` is a fork's parent copies. When the folder the chat works in moves to a copy, the list is written into that copy inside the same hold (`realign`; a fork passes `False`, its route writes the list). Isolating never frees a sandbox: a copy cut from a repository in it keeps it (`sandbox_cleanup`). | ✅ |
| `fork.py` | Core | `isolate_forked_chat`: the copies of a new fork when it needs them; refuses with `FORK_NOT_ISOLATED` when it cannot get all of them. Neither isolation writes the fork's list (`realign=False`); the fork route does. | ✅ |
| `state.py` | Core | `list_states` (every copy as it is on disk now, a few reads at a time) and `diff_of` (the changed files as before and after text, since the last commit or since the copy began). | ✅ |
| `deliver.py` | Core | `commit_changes`, `read_push_target`, `push_changes`, `open_pull_request`: one delivery step each, one at a time per chat. | ✅ |
| `remove.py` | Core | `remove_copy` (the user's), `dispose_chat_worktrees` (chats that are gone: save, then remove) and `sweep_orphans` (the same for chats whose teardown failed, then the shared sandboxes those copies kept are reclaimed). Rescues a detached HEAD holding own commits (or uncommitted edits during teardown) onto `<branch>-detached`, keeping the directory if an unfinished operation or rescue failure occurs. `remove_copy` writes the list back into the folder the chat returns to, inside its hold. | ✅ |
