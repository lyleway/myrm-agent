# Kanban Toolkit Architecture

## Purpose

Durable multi-task scheduling with heartbeat monitoring, zombie detection,
auto-block on consecutive failures, transient error smart backoff, and
per-task retries.

Protocol-first architecture with strict framework-business separation.

## Layer Placement

```
┌─────────────────────────────────────────────┐
│  Frontend (KanbanSection + KanbanBoardView) │  UI layer
├─────────────────────────────────────────────┤
│  Server: api/kanban/ (REST endpoints)       │  HTTP layer
├─────────────────────────────────────────────┤
│  Server: services/kanban/ (KanbanService)   │  Business orchestration
├─────────────────────────────────────────────┤
│  Server: core/kanban/adapters/              │  Persistence adapters
│  (SqlAlchemyKanbanStore, ORM mapping)       │  (implements Protocol)
├─────────────────────────────────────────────┤
│  Harness: toolkits/kanban/                  │  Framework layer
│  (types, protocols, dispatcher, tools)      │  (pure domain + engine)
└─────────────────────────────────────────────┘
```

## Key Design Decisions

1. **Protocol-first**: `KanbanStore`, `TaskRunner`, `CompletionVerifier`,
   `TaskSpecifier`, and `TaskDecomposer` are `Protocol` classes. The harness
   defines behavior; the server injects concrete implementations.

2. **Event-driven dispatch**: `KanbanDispatcher` uses `asyncio.Event` for
   wake-on-change instead of fixed-interval polling. Tasks are processed
   immediately when added, not on the next poll cycle.

3. **Heartbeat + Zombie detection + Progress notes**: Running tasks send periodic
   heartbeats with exception-tolerant retry (store transient errors log a warning
   but do not crash the heartbeat loop). The zombie loop reclaims tasks whose
   heartbeat exceeds `zombie_timeout_seconds`.
   Agents can also send manual heartbeats with a `note` parameter to report granular
   progress (e.g. "Step 2/5: Parsing data…"). Notes are stored on `KanbanTask.progress_note`
   for instant UI display and appended to the event log as `HEARTBEAT` events for audit.
   Notes are automatically cleared when a task completes, fails, or is reclaimed as a zombie. When a note is provided,
   a `heartbeat_progress` event is emitted via the dispatcher's event callback chain,
   enabling real-time SSE push to the frontend.

4. **Auto-block + Block semantics (BlockKind)**: Tasks that fail
   `auto_block_after_consecutive_failures` times are moved to BLOCKED status with
   `block_kind=HUMAN` to prevent infinite retry loops. The `BlockKind` enum
   (HUMAN / SCHEDULED / EXTERNAL) semantically distinguishes *why* a task is blocked:
   - `HUMAN`: Needs human intervention (e.g. PR review, manual approval, auto-blocked failures).
   - `SCHEDULED`: Waiting for a specific time — dispatcher auto-unblocks when `scheduled_until` passes.
   - `EXTERNAL`: Waiting for an external event (e.g. CI/CD pipeline, webhook callback).
   The `_zombie_loop` calls `_wakeup_scheduled_tasks()` each cycle, which queries
   `list_due_scheduled_tasks(board_id)` for BLOCKED+SCHEDULED tasks past their deadline,
   moves them to READY, and emits `UNBLOCKED` events with `source=auto_schedule`.
   `kanban_block` tool accepts an `until` param (ISO-8601 or duration shorthand like `30m`, `2h`)
   to create scheduled blocks. Frontend renders distinct icons per block kind and a live
   countdown for scheduled blocks.
   `blocked_reason`, `block_kind` and `scheduled_until` describe one block, so they exist only
   while `status == BLOCKED`: `kanban_unblock`, `kanban_cancel_task`, a worker's
   `kanban_complete`, the scheduled wake-up, the dispatcher's manual `reclaim_task`, the
   in-memory store's plan removal and its `transition_task_status` clear all three when a task
   leaves BLOCKED.
   A `KanbanStore` implementation applies the same rule on every path that changes status
   without saving a cleaned task object (`transition_task_status`, `revise_plan` removal),
   or enforces it once where it writes rows (the server does this in its row mapping).

5. **Chat session linkage**: When an orchestrator creates tasks from a chat session,
   `metadata.source_chat_id` is injected server-side (not exposed in LLM tool schema).
   Orchestrator `kanban_list_tasks` auto-scopes to the session via closure (no schema change).
   The REST list endpoint supports `source_chat_id` filtering; the board UI reads
   `?source_chat=` from the URL. Task drawer links back to the originating chat.

6. **Completion Verification (Hallucination Gate)**: When a `CompletionVerifier` is
   injected into the dispatcher, it intercepts `_handle_success` before marking a task
   COMPLETED. Tasks with `metadata["completion_criteria"]` trigger verification; tasks
   without criteria pass through as `UNCONFIGURED` and record that outcome. Verification
   outcomes split into unconfigured/passed, quality-failed (routes to `_handle_failure`
   with the existing retry/auto-block budget even after an earlier transient judge fault),
   and judge-unavailable (timeout / exception / invalid verdict): judge faults preserve the
   worker result, retry only the missing semantic decision a bounded number of times
   (`dispatcher_verification.py`), and fall back to a HUMAN block without re-dispatching the
   worker. Each verification loop runs inside the verifier's optional `verification_cycle`
   context so shell-result caches never cross worker runs, and every retry/writeback checks
   a semantic task/run snapshot (status, result, completion_criteria, workspace/branch/repos,
   agent_id/external_agent) so unrelated title/description edits are preserved while a cancelled,
   rewritten, reassigned or re-queued task is never overwritten; a still-RUNNING task whose
   semantic fields changed during verification has its run reclaimed and moves to HUMAN review.
   The verifier's own LLM judge call is bounded by 60 seconds, while the dispatcher's outer
   guard budget adds every configured shell criterion's `timeout_seconds` on top so legitimate
   long shell tests are not killed as judge timeouts; the task heartbeat keeps refreshing until
   the outcome handler returns (stopped in `finally`), so a judge retry chain is never
   zombie-reclaimed into a worker re-dispatch.

7. **Complete event chain**: Every lifecycle transition produces a `TaskEvent`.
   Task creation emits `CREATED`, status moves emit their corresponding kind,
   and `list_events` supports `since_id` for incremental catch-up.

8. **Task dependency DAG**: Tasks can declare dependencies via `TaskEdge`
   (parent→child). New tasks with dependencies start in `BACKLOG`. When all
   parents reach a terminal status, the dispatcher's `_promote_dependents`
   automatically moves children to `READY` and emits a `PROMOTED` event.
   Cycle detection uses DFS at edge-insertion time to guarantee a valid DAG.

9. **TRIAGE inbox + LLM Specifier**: `TRIAGE` is the inbox state for rough
   user ideas pending LLM-driven rewrite into a structured spec (Goal /
   Approach / Acceptance criteria / Out of scope). The dispatcher treats
   TRIAGE as opaque — never claimed for execution. The `TaskSpecifier`
   protocol owns the LLM call and returns a `SpecifyOutcome` (never raises
   for expected failure modes — failures surface via `ok=False` so batch
   sweeps can continue). Only `BACKLOG / READY / ARCHIVED` are valid
   transitions out of TRIAGE (`_TRIAGE_ALLOWED_TARGETS` enforces it).
   Apply persists the spec body and flips TRIAGE → READY (or BACKLOG if
   dependencies are unmet); Reject leaves the task in TRIAGE for retry;
   Regenerate is a dry-run that does not touch the store.

10. **LLM Decomposer**: `TaskDecomposer` protocol breaks a TRIAGE task into a
    DAG of child tasks. Returns `DecomposeOutcome` with `fanout` flag — when
    the LLM decides no decomposition is needed, `fanout=False` and the
    outcome carries `new_title`/`new_body`/`new_assignee` so the server
    layer can auto-promote TRIAGE→READY (Specify fallback) without a
    second LLM call. Each `DecomposeChildSpec` carries title,
    body, optional assignee, and `parent_indices` (index-based references
    resolved to real task IDs at persistence time). Apply creates children
    atomically and records a `DECOMPOSED` event on the parent.

11. **Role-scoped tool loading**: `create_kanban_tools(mode=...)` loads tools by role:
    - `worker` (6 tools): kanban_show, kanban_complete, kanban_block, kanban_heartbeat,
      kanban_comment, kanban_attach. Worker tools auto-bind to `current_task_id` via closure and enforce
      ownership — a worker cannot operate on other agents' tasks (prompt injection defense).
      Exception: `kanban_comment` is intentionally unrestricted — workers can comment on
      any task (own or sibling) for cross-task coordination. Comments are consumed by
      `context_builder._gather_comments()` and injected into the worker's context.
      `kanban_complete` sets `metadata.completion_intent=True`, writes `summary` to
      `task.result`, and keeps the task RUNNING until the dispatcher's CompletionVerifier
      passes. Frontend shows `status.verifying` when intent is set. Optional `metadata`
      JSON stores structured handoff at `task.metadata["handoff"]`.
    - `orchestrator` (6 tools): kanban_add_task (announces every reply to the chat stream through
      `announce_tool_result`: the message's task card is read from an added task, the error mark on the step
      from a refused one), kanban_list_tasks (board list or
      single-task read via `task_id`; optional `include_stats`; board list defaults to 50 rows,
      max 200, with `truncated` metadata), kanban_unblock (returns ``dependencies_met``;
      ``waiting_on_dependencies`` when parents remain open), kanban_cancel_task (archives
      READY/BACKLOG/BLOCKED/FAILED tasks; for RUNNING tasks also cancels the worker
      execution via dispatcher; IN_REVIEW tasks are rejected — the approval gate only
      resolves via approve/reject), kanban_retry_task (resets a FAILED task to READY with
      cleared failure counters; optionally updates description for better worker guidance),
      kanban_revise_plan (atomically revises the board DAG plan).
    Board/task field edits and delete use server REST/GUI only — not LLM tools.

12. **Dispatcher-only status guard**: Agents cannot move tasks to RUNNING — only the
    dispatcher sets that status when claiming a task. Prevents status drift.

13. **Idempotency key**: `kanban_add_task` accepts an optional `idempotency_key` stored
    in task metadata. Duplicate creations with the same key return the existing task
    instead of creating a new one — makes agent retries safe.

14. **Conditional loading via `enable_kanban` flag**: Default agents do not bind any kanban tools
    (`DEFAULT_ENABLED_BUILTIN_TOOLS` = `web_search` + `memory` only). The server's `profile_resolver`
    maps `"kanban" in enabled_builtin_tools` to `enable_kanban=True`. Binding is
    resolved by `myrm-agent-server/app/ai_agents/general_agent/kanban_tool_mode.py`:
    chat orchestrators default to 5-tool `orchestrator` mode; `KanbanTaskRunner` binds
    6-tool `worker` mode when `kanban_current_task_id` is set; board management uses
    REST/GUI.

15. **Task-level timeout (max_runtime_seconds)**: Each task can declare an optional
    `max_runtime_seconds` limit. The `TaskRunner` enforces this via `asyncio.wait_for`,
    falling back to its own default timeout when the task has no explicit limit. On
    timeout, the runner raises `TaskTimeoutError` (carries `elapsed_seconds` and
    `limit_seconds`). The dispatcher catches `TaskTimeoutError` separately from generic
    `Exception`, emitting `TIMED_OUT` events with audit-grade payload before routing
    through the standard retry/auto-block/fail pipeline with `TaskRunOutcome.TIMED_OUT`.

16. **Task-level skills (extra_skill_ids)**: Each `KanbanTask` carries an optional
    `extra_skill_ids: list[str]` that specifies additional skills the executing agent
    should load for this task only — without modifying the agent profile's global
    `skill_ids`. The `TaskRunner` merges profile skills with task-level skills via
    ordered deduplication (`dict.fromkeys`), preserving profile-first ordering.
    `DecomposeChildSpec` carries `extra_skill_ids: tuple[str, ...]` so decomposers
    can assign specialized skills to individual child tasks (e.g. "translation" for
    a localization subtask). All four input channels are supported: GUI create form,
    REST API (`TaskCreate.extra_skill_ids`), Agent Tool (`kanban_add_task skills=`
    comma-separated), and decompose workflow.

17. **Post-execution status guard (reclaim race protection)**: `_handle_success`,
    `_handle_failure`, and `_handle_timeout` all re-read the task from the store and
    verify `task.status == RUNNING` before writing results. When the agent called
    `kanban_block`, `_handle_failure` finalizes the run as BLOCKED. For all other
    non-RUNNING statuses (e.g. user reclaim during execution), the run is closed as
    `RECLAIMED`. Completion gate: only `_handle_success` + verifier may set COMPLETED;
    stream text alone never completes a task.

18. **Manual reclaim (operator-driven task abort)**: `KanbanDispatcher.reclaim_task(task_id, reason)`
    enables external callers (e.g. REST API, GUI) to immediately cancel a RUNNING task's
    asyncio worker, close the active run as RECLAIMED, reset the task to READY with
    cleared failure counters, and emit a RECLAIMED event with `{manual: true}`. Uses
    `_task_id_to_exec` dict for O(1) task→worker lookup and `asyncio.Task.cancel()` for
    graceful in-process interruption (no SIGTERM/SIGKILL needed). Both `_reclaim_task`
    (automatic zombie reclaim) and `reclaim_task` (manual operator reclaim) cancel the
    active worker before resetting task status, preventing duplicate execution when a
    task is reclaimed while its worker is still alive.

19. **Worker Lifecycle Guidance Injection**: `get_worker_lifecycle_guidance()` is a pure
    function that generates concise operational instructions for kanban worker agents.
    Injected by the server's agent factory into the system prompt when `kanban_tool_mode="worker"`.
    Covers: mandatory complete/block termination, heartbeat cadence (dynamically parameterized
    based on `zombie_timeout_seconds`), retry diagnosis awareness, completion metadata,
    cross-task comments, and file attachment guidance for produced deliverables.
    Prevents tasks from getting stuck due to agents not knowing the lifecycle protocol.

20. **Task-level workspace / worktree isolation**: Each `KanbanTask` carries optional
    `workspace_path` and `branch` fields. `BoardSettings.default_workdir` provides a
    board-level default. The server's `resolve_workspace()` (task_runner/worktree.py) resolves the
    effective workspace (task-level > board-level default). When `branch` is set, the
    runner calls `create_worktree()` (worktree.py) which executes `git worktree add`
    to create an isolated checkout under `<workspace>/.worktrees/<branch>-<task_id[:8]>`.
    The resolved
    workspace is passed to `GeneralAgentParams.declared_allowed_roots`, binding the
    agent's file operations to the worktree. A `BRANCH_SWITCHED` event is emitted
    only when the worktree is newly created (not on repeat resolutions, so frequent
    resolutions such as per-attach calls stay event-silent). On task archive, `cleanup_worktree()`
    runs `git worktree remove` to reclaim disk. This enables conflict-free parallel
    coding by multiple agents on the same repository. A task may also carry `extra_repos`
    (further repository folders, fixed when the task is created); like `workspace_path` the
    harness only stores and carries them — which folders count, how a worktree is made per
    repository and how each one lands stay with the host.

21. **Transient error smart backoff**: When `_apply_failure_pipeline` encounters a
    retriable error matching `_TRANSIENT_ERROR_RE` (429 rate-limit, 503 service
    unavailable, quota exceeded, capacity overloaded), the task is moved to
    `BLOCKED` with `block_kind=SCHEDULED` and `scheduled_until` set to
    `now + 15 minutes` instead of immediately re-queuing as READY. The existing
    `_wakeup_scheduled_tasks` mechanism in the zombie loop auto-unblocks the task
    when the backoff period expires, resetting `consecutive_failures` to 0. This
    prevents the dispatcher from exhausting the retry budget on errors that cannot
    resolve instantly (API quota resets on a timer, maintenance windows end
    naturally), eliminating unnecessary human intervention for auto-blocked tasks.
    The `auto_block_after_consecutive_failures` threshold still takes priority —
    if the task has already exceeded the threshold, it auto-blocks as HUMAN
    regardless of the transient pattern.

22. **Startup orphan rescue**: `_rescue_orphaned_tasks()` runs once during
    `start()` before the dispatch/zombie loops begin. It queries
    `list_running_tasks` for the board and reclaims every task that has no
    active execution handle in `_task_id_to_exec` — i.e. tasks left in
    RUNNING state by a prior process crash. Uses the same `_reclaim_task`
    pipeline (retry budget check → auto-block → fail → event/emit) so
    behaviour is identical to zombie detection, just immediate (< 1 s vs
    60–120 s zombie timeout). On `InMemoryKanbanStore` this is a harmless
    no-op (data lost on restart); on persistent stores (e.g.
    `SqlAlchemyKanbanStore`) it eliminates the post-restart "ghost RUNNING"
    window entirely.

23. **Goal Loop Mode (goal_mode)**: Each `KanbanTask` carries optional `goal_mode: bool`
    (default False) and `goal_max_turns: int | None` fields. When `goal_mode=True`, the
    server's `TaskRunner` creates a `GoalProvider` (via `GoalRegistry`) and injects it
    into the agent's `runtime_context`, enabling the harness `StreamExecutor` to drive
    autonomous multi-turn execution until the objective is semantically met or the
    budget is exhausted. The existing Goal infrastructure (4-dim budget, semantic judge,
    convergence detection, WAIT state, acceptance criteria verification) is fully reused
    — zero harness-layer changes required. Goal terminal status maps to Kanban outcomes:
    `COMPLETE` → task success, `BUDGET_LIMITED` → task failure with budget info,
    `PAUSED/NEEDS_HUMAN_REVIEW` → task failure with pause reason. The `GoalProvider`
    is unregistered from `GoalRegistry` in the runner's `finally` block to prevent leaks.

24. **Per-task model override (model_override)**: Each `KanbanTask` carries an optional
    `model_override: str | None` field in `'provider/model'` route form. When set, the
    server `TaskRunner` resolves this model for the task instead of the agent profile
    default — enabling task-level cost governance and model specialization. Child tasks
    created via decomposition inherit the parent's override unless they specify their own.
    The `kanban_add_task` orchestrator tool accepts a `model` parameter; the API layer
    validates overrides against enabled providers (400 on unresolvable models) to prevent
    silent runtime fallback.

25. **Human approval gate (require_approval → IN_REVIEW)**: Each `KanbanTask` carries an
    optional `require_approval: bool = False`. When a `require_approval` task's run passes
    verification, `_handle_success` routes it to `IN_REVIEW` instead of `COMPLETED` and
    emits `REVIEW_REQUESTED`. `approve_task(task_id, approver)` promotes `IN_REVIEW` →
    `COMPLETED` (clears failure counters, records `APPROVED` event, promotes dependents);
    `reject_task(task_id, reason, approver)` returns the task to `READY` with the reason
    echoed into `task.error`, resets `retry_count`/`consecutive_failures` so rework gets a
    fresh budget, and records a `REJECTED` event. Both are operator-driven (REST/GUI only —
    no LLM tool) and idempotent no-ops when the task is not `IN_REVIEW`. Both transitions
    use the store's atomic `transition_task_status` CAS (`expected_status` guard), so
    concurrent approve/reject calls resolve exactly once and loser calls observe the
    post-transition state without emitting duplicate events. Rejected reasons surface in
    the worker context under `## Review history` (via `context_builder`). `task.error` is
    cleared on any verified success path (IN_REVIEW or COMPLETED) to match the `reclaim`
    semantics — a task that is successfully re-submitted never carries a stale rejection
    reason. The flag is mutable while the task is active (server-side `update_task` guards
    the edit: TRIAGE/BACKLOG/READY/RUNNING/BLOCKED may toggle it, while IN_REVIEW and
    terminal states reject the change) — the harness never mutates `require_approval`
    post-creation, so the guard lives in the business layer only.

26. **Runtime board hot-swap (refresh_board)**: `KanbanDispatcher.refresh_board(board)`
    replaces the dispatcher's board reference in place (rejects mismatched board_id).
    The dispatch loop, zombie loop, and per-task heartbeat loop all re-read
    `self._board.settings` on every cycle, so edits to `max_concurrent_tasks`,
    `zombie_timeout_seconds`, and `heartbeat_interval_seconds` take effect on the next
    wake cycle while already-executing tasks keep running untouched — no dispatcher
    restart required. The server's `update_board` calls this whenever board settings
    change, so the live scheduler and the persisted config never diverge (the GUI's
    concurrency badge reflects what the dispatcher actually enforces).

27. **Formal Replanner (DAG Revision)**: `KanbanStore.revise_plan(spec: PlanRevisionSpec) -> PlanRevisionOutcome`
    provides an atomic transaction mechanism to mutate tasks (add, update, remove) and DAG
    dependency edges within a single batch. All changes are validated against completed task
    immutability (COMPLETED/IN_REVIEW tasks cannot be altered or removed) and full-graph
    acyclicity (DFS cycle detection on a shadow graph). Successful revisions emit `PLAN_REVISED`
    audit events, terminate running executions for mutated tasks, cascade-unblock ready downstream tasks,
    and wake the dispatcher.

28. **Goal↔Kanban Long-Run Bridge SSOT**: `TaskExecutionResult` allows TaskRunners
    (such as goal-mode runners) to return explicit outcomes (`SUCCESS`, `BLOCKED`, `FAILURE`)
    with typed `BlockKind`, `blocked_reason`, `scheduled_until`, and `metadata_patch`.
    When a goal enters `PAUSED`, `WAIT`, `NEEDS_HUMAN_REVIEW`, or `BUDGET_LIMITED`, the runner
    yields a structured `TaskExecutionResult.blocked(...)`. The dispatcher handles this via
    `_handle_blocked`, cleanly transitioning the task to `TaskStatus.BLOCKED` with
    `TaskRunOutcome.BLOCKED` and `TaskEventKind.BLOCKED` without incrementing `consecutive_failures`
    or triggering crash degradation. When unblocking a goal-mode task, the server orchestrator
    automatically synchronizes with `GoalRegistry` to resume the goal, maintaining a bidirectional SSOT.

29. **Manual retry of FAILED tasks (`retry_task`)**: FAILED is terminal for the automatic
    pipeline, so the way back is an explicit decision. `retry_failed_task(store, task_id, ...)`
    (`retry.py`) is the single definition shared by the operator path
    (`KanbanDispatcher.retry_task`, REST/GUI) and the orchestrator tool (`kanban_retry_task`):
    it resets the budget (`error`, `retry_count`, `consecutive_failures`,
    `block_cycle_count`, `completed_at`, `progress_note`), optionally replaces `description`,
    moves the task to READY and records a `RETRYING` event with `source` (`human` /
    `orchestrator`). The reset is saved while the task is still FAILED (no worker can claim
    it yet, so the full-row save cannot clobber a claim) and the status change is the store's
    `transition_task_status` CAS; a per-store lock serialises concurrent double-submits so
    only the first applies. A task that is not FAILED comes back unchanged with
    `applied=False` and nothing is emitted. Only an applied retry emits `task_retrying` and
    wakes the dispatcher. Dependents already promoted by the failure are not re-run; the
    re-run sees the earlier attempts through the `Prior attempts` section of the worker
    context.

30. **Cooperative stop (`KanbanDispatcher.stop`)**: the dispatch and zombie loops are never
    cancelled while they are inside a store call. `stop()` clears `_running`, wakes the
    dispatch loop and sets `_stop_event`; every loop sleep (`_sleep_unless_stopped`) returns
    at once on that event, and a loop that is mid-iteration finishes its current store call
    and leaves at the iteration boundary without claiming further work. `_join_loops()` waits
    `_LOOP_EXIT_GRACE_SECONDS` for the loops to leave, cancels stragglers only as a fallback,
    waits the same grace again and finally abandons a loop that ignores cancellation with a
    warning, so `stop()` always returns. Cancelling a task in the middle of a pooled database
    call can make the driver tear the connection down twice and leave the shutdown waiting on
    a worker thread that is already gone; ending loops at a boundary keeps the connection
    lifecycle single-owner. `start()` clears `_stop_event`, so a stopped dispatcher can start
    again.

## Domain Model

- `KanbanBoard`: Top-level grouping with `BoardSettings` (includes `default_workdir`, `block_recurrence_limit` for block→unblock→TRIAGE escalation)
- `KanbanTask`: Unit of work with 9-state lifecycle (TRIAGE → BACKLOG → READY → RUNNING → COMPLETED/FAILED/BLOCKED/ARCHIVED, plus IN_REVIEW on the verified-success path of `require_approval` tasks), with `block_kind` (HUMAN/SCHEDULED/EXTERNAL) and `scheduled_until` for semantic blocking, `block_cycle_count` for detecting block→unblock cycling, `attachments: list[TaskAttachment]` for multimodal file references, `workspace_path` and `branch` for worktree isolation, `goal_mode` and `goal_max_turns` for autonomous multi-turn goal loop execution, `model_override: str | None` for per-task LLM selection overriding the agent profile default, and `require_approval: bool` for the human approval gate
- `TaskAttachment`: Immutable file attachment (file_id, filename, mime_type, size_bytes, content_ref) with polymorphic content_ref (HTTP URL / vault pointer / inline data)
- `BlockKind`: Sub-type enum for BLOCKED tasks (HUMAN / SCHEDULED / EXTERNAL)
- `TaskEdge`: Directed dependency edge (parent→child), forms a DAG with cycle rejection
- `TaskClaim`: Worker ownership record
- `TaskPriority`: URGENT > HIGH > NORMAL > LOW
- `TaskRun`: Independent record per execution attempt (run_id, worker_id, outcome, duration)
- `TaskRunOutcome`: COMPLETED / BLOCKED / CRASHED / RECLAIMED / TIMED_OUT
- `TaskEvent`: Persistent lifecycle event for audit and catch-up
- `TaskEventKind`: CREATED / CLAIMED / ASSIGNED / COMPLETED / FAILED / BLOCKED / UNBLOCKED / RETRYING / RECLAIMED / PROMOTED / ARCHIVED / HEARTBEAT / USER_COMMENT / VERIFICATION_FAILED / BRANCH_SWITCHED / MERGE_CONFLICT / SPECIFIED / DECOMPOSED / TIMED_OUT / COMPLETION_REQUESTED / EDITED / REVIEW_REQUESTED / APPROVED / REJECTED / PLAN_REVISED / RACE_STARTED / RACE_DECIDED
- `TaskExecutionOutcome`: SUCCESS / BLOCKED / FAILURE
- `TaskExecutionResult`: Structured outcome container for TaskRunner (supports explicit block_kind, blocked_reason, scheduled_until, metadata_patch)
- `TaskTimeoutError`: Exception raised when a task exceeds its `max_runtime_seconds` limit (carries `elapsed_seconds`, `limit_seconds`)
- `SpecifyOutcome`: Result of a single Specifier pass (ok, new_title, new_body, reason, prompt_tokens, completion_tokens, persisted)
- `DecomposeChildSpec`: Spec for a single child task (title, body, assignee, parent_indices)
- `DecomposeOutcome`: Result of a Decomposer pass (ok, fanout, children, rationale, tokens, persisted, child_ids, new_title, new_body, new_assignee)
- `PlanRevisionSpec`: Batch revision DTO specifying task additions, updates, removals, and edge changes
- `PlanRevisionOutcome`: Strongly-typed result of an atomic plan revision (ok, reason, added/updated/removed task IDs and edges)
- `TaskReplanner`: Protocol contract for AI-driven DAG replanning


## File Inventory

| File | POS |
|------|-----|
| `types/` | 纯领域类型子包：`enums.py`（状态/阻塞/优先级/运行与事件/验证结局枚举及派生集合）、`metadata.py`（来源会话与完成意图键）、`models.py`（Board/Task/Edge/附件，含任务的 `external_agent` 与 `external_permission_mode`）、`records.py`（Claim/Run/Event/校验与执行结果，`VerificationResult` 带 outcome/evidence/retryable）；门面保持原导入面。详见 [types/_ARCH.md](types/_ARCH.md) |
| `protocols.py` | KanbanStore (CRUD + edges + runs + events + `transition_task_status` 原子 CAS) + TaskRunner + CompletionVerifier + TaskSpecifier + TaskDecomposer protocol contracts |
| `stores.py` | InMemoryKanbanStore (test/reference, with DFS cycle detection) |
| `dispatch_gate.py` | `DispatchGate` — the per-task question the dispatcher asks its host before claiming a READY task (exported from the package root) |
| `dispatcher.py` | Event-driven scheduler facade — event emission, wake, board hot-swap and the start/stop lifecycle (cooperative `stop`) |
| `dispatcher_dispatch.py` | Dispatch loop and single-task execution mixin: the loop asks `DispatchGate(task)` about each READY task before claiming it (a task the host cannot run now stays queued and is asked about again on the next wake cycle, while the tasks it can run go on; a refused task does not use up a slot), execution bookkeeping failures become one log line; task heartbeat runs through the outcome/verification handler and is cancelled in `finally`; owns the cooperative loop shutdown (`_sleep_unless_stopped`, `_join_loops`) |
| `dispatcher_outcome.py` | Success/blocked handling mixin: completion verification outcome routing (unconfigured/passed with fresh-task completion preserving unrelated edits, quality-failed via `_handle_failure`, judge-unavailable via bounded semantic recovery then HUMAN block with preserved result and verification metadata), stale-verification handling (silently abandon cancelled/archived/requeued tasks; reclaim run and HUMAN-block a still-RUNNING task whose semantic fields were edited), IN_REVIEW routing, result persistence and dependency promotion (`_promote_dependents`); a run's token usage and cost are taken from the stored task (`take_run_usage`) into the run record |
| `dispatcher_verification.py` | Verification recovery loop and semantic-snapshot guard: enters the verifier's optional `verification_cycle` context (per-run shell cache scope), captures the verification-relevant task snapshot, runs verifier with an outer timeout budget equal to the judge timeout plus configured shell timeouts, retries `JUDGE_UNAVAILABLE` up to a bounded limit, and returns fresh current task / stale signal; serializes the persisted verification record (outcome/attempts/evidence) |
| `dispatcher_failure.py` | Failure/timeout/retry pipeline mixin for KanbanDispatcher, plus the `retry_task` entry point for FAILED tasks; a failed run's usage is taken the same way (`take_run_usage`) |
| `retry.py` | `retry_failed_task` — the single manual-retry implementation (reset, CAS to READY, audit event, double-submit lock) shared by the dispatcher and the orchestrator tool |
| `dispatcher_zombie.py` | Zombie detection, heartbeat monitoring, scheduled wakeup, and startup orphan rescue mixin (its loop sleeps end on stop) |
| `diagnostics.py` | Task diagnostic framework — DTOs, DiagnosticRule Protocol, DiagnosticEngine |
| `kanban_agent_tools.py` | Facade — `create_kanban_tools` factory, shared helpers (`_parse_until`; `_until_example`, the future time an unreadable `until` is answered with; `get_worker_lifecycle_guidance`), routes to worker/orchestrator sub-modules |
| `_worker_tools.py` | Worker-scoped LLM tools (6 tools: show/complete/block/heartbeat/comment/attach) with ownership enforcement |
| `_add_task_tool.py` | `build_add_task_tool`: the `kanban_add_task` LLM tool (idempotency key, dependencies, per-task skills and model); announces every reply to the chat stream through `announce_tool_result`, which is where the message's task card and the error mark on a refused call's step are read from |
| `_orchestrator_tools.py` | Orchestrator-scoped LLM tools (6 tools: add_task/list_tasks/unblock/cancel_task/retry_task/revise_plan) for task lifecycle management; `add_task` comes from `_add_task_tool.py` |
| `context_builder.py` | Worker context assembly helper for TaskRunner implementors — includes parent result + handoff metadata propagation + `build_multimodal_query()` for assembling TaskAttachment objects into LLM-compatible multimodal content blocks |
| `__init__.py` | Public API re-exports |
