# app/api/session_worktrees/

## Overview
HTTP endpoints of the per-chat git worktrees, mounted under `/session-worktrees`. The layer owns status codes, the data contracts and the gate; what a copy is, where it lives and what removal keeps is decided by `services/workspace/session_worktree/`.

| Endpoint | Purpose |
|----------|---------|
| `GET /session-worktrees/chats/{chat_id}` | The chat's copies, each with its branch, commits and uncommitted files, and `delivery_unavailable` (why this connection may not push). |
| `POST /session-worktrees/chats/{chat_id}` | Give the chat a copy of every repository it works in and point it at them; answers with what was created, what was skipped and why, and how many uncommitted files each source folder holds that the copy does not. |
| `GET /session-worktrees/chats/{chat_id}/{worktree_id}/diff?scope=` | Changed files as before and after text: `since-start` (default) or `uncommitted`. |
| `POST /session-worktrees/chats/{chat_id}/{worktree_id}/commit` | Commit everything the copy changed on its own branch. |
| `DELETE /session-worktrees/chats/{chat_id}/{worktree_id}?discard=` | Remove a copy and point the chat back; refused (409, `undelivered-work`, with the file count) while it holds uncommitted files unless `discard`. |
| `GET …/{worktree_id}/push-target` · `POST …/push` · `POST …/pull-request` | Where a push would go, the push to the url the person was shown, a pull request (without a signed-in `gh` the answer says why and links to open one). Gated. |
| `GET /session-worktrees/setup` · `PUT /session-worktrees/setup` | How a new copy is prepared: files to copy, directories to link, a command. |

Design decisions:
1. **Reasons are machine-readable.** The first detail of an error is `reason=<enum value>`; the client picks its own wording and shows the message only when it knows no reason. A refused removal also carries `files`. Failures of the remote the user pushes to are 424, never 401 or 403, so no client mistakes them for its own session ending.
2. **Delivery and the setup command are for a trusted connection only.** `require_delivery` (a dependency of every delivery route) answers 403 with `deployment` (a hosted sandbox: the account is the operator's) or `remote` (a connection the server does not trust with the agent's own shell tools, or one the middleware did not describe). Listing, isolating, diffing, committing and removing change nothing outside the host and stay open to every connection that can reach the chat.
3. **A refused setup write changes nothing.** The command is a shell line that runs as the user whenever a copy is made, so a connection that may not set it can change the files and directories but not plant, change or clear the command; the isolate route runs the command only when the connection may set it.
4. **A push needs the url the person was shown.** `push-target` returns it without credentials; `push` takes it back as `expected_url`, and a remote that points elsewhere by then is refused (409) before anything is sent.
5. **`/setup` is a literal next to the chat prefix**, so it is never read as a chat id.

## File & Submodule Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| `__init__.py` | Package | The router export. | ✅ |
| `router.py` | Router | Mounts the setup, lifecycle and delivery routers under their prefixes. | — |
| `lifecycle_routes.py` | Router | List, isolate, diff, commit and remove; decides whether the setup command may run for this connection. | ✅ |
| `delivery_routes.py` | Router | `push-target`, `push` and `pull-request`, all behind `require_delivery`. | ✅ |
| `setup_routes.py` | Router | Read and write the setup of new copies; refuses a command change from a connection that may not set it. | ✅ |
| `errors.py` | Core | The status code and `reason` detail of every service refusal and delivery failure, the 403 for an action this connection may not take, `require_delivery`, `command_unavailable_for`. | ✅ |
| `schemas.py` | Models | The data contracts: copies and their state, isolation results, diffs, delivery requests and answers, the setup settings. | — |
