# guards/

## Overview
Session-level security guards integrated into tool_interceptor_middleware.

## File & Submodule Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| __init__.py | Package | Session-level security guards integrated into tool_interceptor_middleware. | — |
| context_budget.py | Core | Layer-0 context budget guard; oversized tool results persist via UECD `.context/.../evicted/` when session context exists, else truncate. Emits `evicted_ref` for GUI via `_tool_guards`. Per-run cumulative budget cleared via `reset_context_budget_guard()` in `reset_all_guards()`; preserved on approval resume (`is_resume=True`). `isolated_context_budget_guard()` gives a nested child run a guard of its own; the run of a user installs none, so there the cumulative layers see an empty budget on every result and only the per-result layers act. | ✅ |
| estop.py | Core | Global guard. Checked as the very first step in tool_interceptor_middleware. State persisted at `<state root>/.estop_state.json`. | ✅ |
| tool_turn_budget_guard.py | Core | Layer 5 (Anti-Abuse) guard. Per-user-turn budget for high-cost tools (default: web_search_tool 20 search queries per active_message_id; other tools 1 unit per call). `isolated_tool_turn_budget_guard()` gives a nested child run a guard of its own; the run of a user installs none, so its budget never fills. | ✅ |
| privacy_tracker.py | Shim | Re-exports `core.security.guards.privacy_tracker` for stable import paths. | ✅ |
| prompt_budget.py | Core | Prompt budgeting data models: `CHARS_PER_TOKEN` and `BudgetedSection` (its `pinned` items are charged first, so a budget cut drops the others), the budget unit of the memory context block. | ✅ |
| taint_tracker.py | Core | Tracks session information flow labels and enforces file-to-egress correlation guards. `TAINT_SINK_POLICIES` is keyed by tool name. A fetch or navigation (a permission type of `URL_BEARING_PERMISSIONS`) whose `url` or `urls` values all name a trusted host (`trusted_hosts`, read by `core.security.domain_match`) is not a sink; a call of any other tool is never exempt, whatever arguments it carries. With a `SECRET` label held, command text shaped like a network transfer (`_BASH_EGRESS_RE`) is a sink on every command-bearing channel (`COMMAND_BEARING_PERMISSIONS`: the bash tool and the stdin of a running process), read from the argument that channel executes (`command_text`). Registered third-party-visible tools are dynamic sinks for `SECRET` and `PII_SENSITIVE` (the registry decides, not the static `TAINT_SINK_POLICIES` table, so any send-class tool the business layer lists in the registry is covered without code changes (the layer lists each under the name the model sees; assembling a connector never extends the registry)). Credential-class labels (`SECRET`, `PII_SENSITIVE`) persist across the runs of a session, with or without a source: `record` writes them to a bounded, locked, process-level store keyed by the approval session (`approval_session_var`; least recently used session evicted past `_MAX_TAINT_SESSIONS`, an entry exists only for a session that recorded one) and `reset_taint_tracker` rebuilds the run's tracker from it, because the server runs every turn, an approval resume included, as its own asyncio task and a ContextVar dies with the turn. A run with no session key keeps them in its own context instead; `reset_taint_tracker(persist_session=False)` (unattended runs: their key names a job, task, chat or eval session every execution reuses) neither reads nor writes the store; `reset_taint_session` ends the current session's taint; the store dies with the process. Network-class labels stay per run. | ✅ |
| url_provenance_gate.py | Core | URL provenance gate (shadow mode first, ContextVar-isolated): per-session `URLProvenanceState` bound via ContextVar and reset in `reset_all_guards` (preserving seen URLs on resume); `message_builder` / `post_call` record URLs (`note_query_provenance` / `note_tool_provenance`), and `decide/loop` calls `shadow_judgment` to log four-field `URLProvenanceRecord` entries without blocking; `should_escalate` stays off until shadow thresholds are recalibrated. | ✅ |
| untrusted_ingress_fence.py | Core | Layer 2 call-time tool-denial fence for external untrusted inbound messages; denies destructive shell/write (the bash tool and the text typed into a running process), persistent-state mutation (`PERSISTENT_STATE_MUTATOR_TOOLS`, the set a read-only session denies too: long-term memory save/manage, the kanban orchestrator's mutators, skill installation), desktop control & capture, subagent escalation, cron, and skill management tools at tool-call time; the fenced sets hold tool names only, because the check runs without the call's arguments, and every tool outside the sets, MCP tools included, passes the fence and stays under the regular approval pipeline. `set_untrusted_ingress` flags a whole turn; `untrusted_ingress_scope` flags only the block it wraps (and tasks spawned inside it) and restores the prior state on exit, for hosts that fan work out from a long-lived loop. | ✅ |

| Submodule | Description |
|-----------|-------------|
| loop_guard/ | Unified inefficiency detection (repetition, ping-pong, no-progress, divergence, output-diminishing, error-signature). Contains LoopGuard, detection algorithms, types, stats, and suggestions. |

## Key Dependencies

- `infra`
- `runtime`
- `utils`
