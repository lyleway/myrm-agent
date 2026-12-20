# meta_tools/progress/

## Overview

Main-agent **todo progress meta-tool** — workspace-backed todos for opt-in multi-step tasks (`planning` builtin group).

**Placement rule**: Session-bound todo progress lives under `agent/meta_tools/progress/` (same category as `meta_tools/bash/`). Do not add a sibling directory under `agent/` for LangChain tools, and do not put this in `toolkits/` (toolkits must not import `agent/`).

SSOT: `{workspace_root}/.myrm/progress/<chat>/todos.json` — one list per chat. Chats of a project share its workspace directory, so a single file would let one chat's plan appear in, and hold back, another chat's run. `<chat>` is the chat id with the `chat_` session prefix stripped, cut to one safe path component (`storage.todo_scope`); a run with no chat identity uses `default`. A `todos.json` left directly under `.myrm/progress/` by an earlier layout is not read and not migrated.

## File Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| `__init__.py` | Package | Public exports for progress meta-tool | ✅ |
| `schemas.py` | Config | `TodoItem`, `TodoStore`, plan-compat adapter for Goal API | ✅ |
| `storage.py` | Core | Read/write/merge/delete a chat's todos in the workspace (atomic write via `infra.atomic_write`); `todo_scope` maps a chat id to its directory, defaulting to the running chat (`chat_id_var`); `workspace_todos_exist` is true when any chat has a list; every write first makes `.myrm/progress/` ignore itself in git (`ensure_scratch_dir`), so a plan never reaches the `git status` of the user's project | ✅ |
| `events.py` | Core | `emit_plan_update`: after each `todo_write` wrote the file, put the whole plan (`{goal, revision, todos}`) on the run's custom stream as one `plan_update` event; the stream dispatcher forwards it, the plan panel re-reads the plan the server serves, and the server's stream collector keeps the turn's last snapshot in the saved message's `extra_data["plan"]` so a conversation branch folds back to the plan it held (`runtime/context/tree_state.py`). An emit failure is logged at WARNING and never fails the write | ✅ |
| `todo_write_tool.py` | Core | LangChain `todo_write` factory (main agent, no sub-agent LLM) | ✅ |

## Constraints

- **MAX_TODOS = 20**: Rejects writes that would exceed 20 items (returns error with guidance to merge or simplify).
- **Single in_progress**: When multiple items are set to `in_progress`, only the last one is kept; others are auto-corrected to `pending` with a `note` field in the response.
- **Blocked State Support**: Supports `pending`, `in_progress`, `completed`, `cancelled`, and `blocked` statuses. When an item is marked `blocked`, it releases `in_progress` concurrency to allow dynamic replanning or unblocking.
- **Smart Focus Scheduling**: `ProgressMiddleware` automatically bypasses `blocked` items and prioritizes actionable `in_progress` or `pending` tasks as `Current focus`, appending non-blocking replanning guidance.
- **Precision Completion Diagnostics**: `ProgressMiddleware` distinguishes actionable from blocked items, offering targeted guidance to cancel permanently unfulfillable items via `todo_write(merge=true)` when all remaining items are blocked.
- **Partial Update Support**: In `merge=True` mode, `content` and `status` are independently optional for existing items; omitting `content` preserves the existing description, while omitting `status` preserves the existing lifecycle status (e.g. `in_progress`). New items require `content`.
- **Monotonic Revision Sequence**: `TodoStore` maintains a monotonic `revision` counter incremented on each write, emitted in `plan_update` SSE payloads, and exported via `to_plan_compat()` to guarantee end-to-end client-side state ordering and race condition immunity. A deleted list restarts at revision 1, so revisions order the snapshots of one list only; the branch fold lets the last snapshot by position win.
- **Self-Healing Error Diagnostics**: Invalid status values return the complete list of valid enum values to facilitate agent self-correction.
- **Exclusive execution**: `todo_write` reads, merges and rewrites the file without a lock, so overlapping calls lose updates (forced overlap lost 253–376 of 400 updates across four rounds). It stays correct because `core/security/tool_registry/safety_table.py` registers it in `TOOL_SAFETY_METADATA` with `is_concurrent_safe=False`, which makes the tool-conflict gate (`agent/middlewares/concurrency/tool_conflict_gate.py`) run it alone. Marking it concurrent-safe, or adding an execution path around the gate, needs a write lock first.
- **The receipt is the model's only view of the list after a write**: the focus injection is rendered once per run and then frozen so the prefix cache holds, so the receipt (the whole list, the `summary` counts and the `note` that reports an auto-corrected input) is how the model learns what its `merge` produced. Do not shrink it to an acknowledgement or drop `summary` or `note`.
- **Plan text is injected as written**: item text and `goal` are model-written, and every request of a run carries them unsanitized under a `[SYSTEM INSTRUCTION]` heading at the tail of the latest user message (`agent/middlewares/progress_middleware.py`). Any path that lets untrusted content reach `todo_write` input therefore persists it at that level.
- **Compaction is not covered by the protection lists**: `todo_write` is named in `agent/context_management/infra/schemas/tool_protection.py`, yet in a synthetic request the history compactor still replaced the newest receipt with a placeholder once enough large tool results followed it. How often a real run gets there, and what the model does with the placeholder, is not measured. The file stays the source of truth and the next run renders its focus from it.
- **Checkpoint identity (known limit)**: the goal per-todo pause (`check_todo_checkpoint` in `agent/goals/continuation_checkpoint.py`) counts an item as newly completed when its bare `id` was not among the ids stored at the previous check, so a rewritten list that reuses an `id` already completed does not count and that pause is skipped.

## Bind conditions

- `enable_planning=True`, or resume when any chat has a list (`.myrm/progress/<chat>/todos.json`) in the workspace. Asked while the agent is built, before the chat it serves is known, so it cannot name a chat; the chat is picked at run time (`todo_write`, the focus injection and the completion check all read the running chat's list). A delegated child never resumes, and its run is keyed by its task id: a list it writes (only when its own build enables planning) lands under that id and never in the delegating agent's list.

## Server hydrate (myrm-agent-server)

- `app/services/chat/effective_workspace.find_chat_workspace_root` — the workspace a chat's runs work in (its project's directory, its own workspace, or its `chat_{id}` sandbox); the server reads, rewrites and stashes todos there, always for the one chat (`to_rest_chat_id`)
- `GET /api/v1/goals/{chat_id}/plan` — the chat's own list first, else the plan folded from its active conversation branch; returns plan-compat shape for GoalControlPlane

## Key Dependencies

- `agent.middlewares._session_context` (workspace root)
- `toolkits.code_execution.utils.scratch_dir` (the self-ignoring `.myrm/progress/` directory)
- `utils.event_utils.emit_custom_event_sync` (puts `plan_update` on the run's custom stream)

## Do not place here

- Generic agent-agnostic engines → `toolkits/` (must not import `agent/`)
- Large autonomous engines with separate LLM tool surface → `agent/<domain>/` + thin `meta_tools/<domain>/` (see `goals/` pattern)
