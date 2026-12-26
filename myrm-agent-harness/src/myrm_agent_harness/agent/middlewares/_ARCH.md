# middlewares/

## Overview

Agent middleware system exports. Provides the complete middleware stack (context management, debug logging, tool interception).

Detailed design: [MIDDLEWARE_SYSTEM.md](MIDDLEWARE_SYSTEM.md)

## File & Submodule Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| `__init__.py` | Package | Public middleware exports. | ✅ |
| `_session_context.py` | Internal | Shared ContextVars for the middleware chain; `isolated_terminal_errors()` gives a nested child run a registry of its own. | ✅ |
| `_run_workspace.py` | Internal | `run_workspace`: the `workspace_path` in the LangGraph `Runtime` context a hook receives; shared by `progress_middleware` and `CompletionGuard`. | ✅ |
| `_run_notices.py` | Internal | Request-local notices of one run: `run_scope` (the per-run dict a request carries), `frozen_for_run` (renders a notice on the run's first request and hands back that one rendering on every later request) and `NoticeLedger` (append-only notices, each placed behind the newest stored message when it was written and never written twice; `last_stored_message` finds that message by its id, which only a message the graph stored carries: what a request builds for itself near the stored ones (the notices, the dangling-call patches, the post-compaction hints, the smart fallback's copies) is left without one). Within a run every request extends the one before it, because the provider caches the request prefix and a signed reasoning block is valid only for the prefix it was written under; the todo focus, the circuit-breaker constraints, the MoA advice and the completion directive use it. | ✅ |
| `advisor_risk_trigger_router.py` | Core | Adaptive risk-triggered router for MoA advisor overlay — gates advisor fan-out based on ReplanMiddleware errors, LoopGuard telemetry, fatal error bypass, and immunity/quota gates. | ✅ |
| `clarification_guard_middleware.py` | Core | Enforces single `ask_question_tool` call per turn; answers coexisting or duplicate tool calls with synthetic error ToolMessages (the calls stay in the AI message, so the model reads why they did not run). | ✅ |

| `debug_logger_middleware.py` | Core | Full message list debug logging. | ✅ |
| `plan_confirm_middleware.py` | Core | Plan-phase HITL: intercept first plan and major re-plans via `interrupt()` with 3+ items for user review. | ✅ |
| `progress_middleware.py` | Core | Active todo focus on the tail of the user's own latest message (never on a runtime notice behind it), rendered on the run's first request and shown unchanged on every later one so the cached prefix survives; only for an agent that holds `todo_write`. | ✅ |
| `goal_focus_middleware.py` | Core | ACTIVE goal objective on the tail of the user's own latest message; the line is the same on every request of a run. | ✅ |
| `iteration_closing_middleware.py` | Core | Proactive iteration closing middleware: counts model replies carrying `tool_calls` against the run's round budget; switches the budget-external closing round to `tool_choice="none"` with a stateless tail notice (never written to state, leaving system prompt and tool definitions untouched for Prompt Cache); intercepts defiant closing tool calls in-place (at most 1 retry, then ZH/EN fallback without executing or emitting `tool_start`); defers closing via `abefore_model` (`jump_to="end"`) when steering is pending; marks capped goal segments with `segment_round_capped` inside `awrap_model_call` (so `SecurityGuardrailMiddleware.after_model` still scrubs the closing reply while `CompletionGuard` bypasses rejection). | ✅ |
| `moa_advisor_middleware.py` | Core | Agent-loop MoA advisor overlay — ref fan-out; the advice is a runtime notice written once behind the newest stored message and carried by every later request of the run, so the cached prefix and signed reasoning blocks stay valid (`per_iteration` advice adds up); skip SSE for budget pressure and insufficient refs (`moa_overlay_skipped`), supports injected `privacy_redactor` for reference PII/secret scrubbing. | ✅ |
| `model_call_cancel.py` | Core | Outermost model-call wrapper (first in `build_middlewares`): a Stop while the request is in flight aborts it within one poll interval (`run_until_cancelled`) and raises `OperationCancelledError`, which the stream executor leaves as a Stop, not as a model failure. | ✅ |
| `parallel_tool_calls.py` | Core | `ParallelToolCallsMiddleware`: when `EngineParams.enable_parallel_tool_calls` is set, every model call that offers tools carries `parallel_tool_calls` in `ModelRequest.model_settings` (a setting the request already carries is kept; a call without tools gets none); wired behind every middleware that rewrites the request and ahead of the two guard wrappers below, so a failover rebuild of the graph applies it to the new model too. The field only asks the provider: some providers keep returning several calls in one turn when it is `False`, so nothing downstream may treat a batch as serial. | ✅ |
| `thinking_replay_guard_middleware.py` | Core | `ThinkingReplayGuardMiddleware`: when the provider refuses replayed signed reasoning (`FailoverReason.THINKING_SIGNATURE`), the request is sent once more with every block removed, and the run replays none afterwards (the choice lives in the run dict, so the next run replays again). The executor-level one-shot recovery stays behind it as the last resort. | ✅ |
| `request_view_guard_middleware.py` | Core | `RequestViewGuardMiddleware`: the last model-call wrapper before the provider; hands the digests of the request's messages to the run's cache break detector, which names the first message where a request stopped extending the previous one. Records only, never rewrites. | ✅ |
| `rate_limit.py` | Core | Proactive provider 429 throttling. | ✅ |
| `replan_middleware.py` | Core | Dynamic replan loop on tool errors. It counts each tool's failures in one dict that `reset_replan_attempts` binds when a run starts and every tool call and model call updates in place, since a value bound inside such a call ends with it; `get_replan_error_summary`, `get_max_consecutive_replan_errors` and the advisor router read that dict. The self-correction guidance and the stop instruction it appends for the model open with the constants of `core/security/model_directed_notes.py`, so the person watching the run is shown only the error before them. On the tool-call chain it sits inside `tooling/tool_interceptor_middleware.py`, so it answers a failed call first and the result carries a `ToolErrorCategory` only when its fault side is not the tool's own: the one a `ToolError` declares (a guardrail block, not a failed command), or `config_or_auth` for a search failure only the owner of the search configuration can fix (`terminal_errors.is_search_config_or_auth_error`; the search tool raises it as a search error, not as a `ToolError`). It files a typed configuration, credential or launch failure for the circuit breaker (`terminal_errors.register_config_or_auth_error`) and no sandbox category, which is read from command output: a refused local connection or a read-only `.git` must not disable the web, browser or write tools for the rest of the run. The result that stops a tool for good also names its limit under `ENGINE_LIMIT_KWARG`, which `agent/streaming/tool_error_events.py` reads instead of the result's words. | ✅ |
| `session_access_middleware.py` | Core | Inject the directory access context (`<session-access>` block: the workspace, the declared roots and the session's HITL grants) before a model call when the history does not carry it yet (marker dedup); returns only the new message, built by `runtime_system_message` so models that only advise are not shown the paths. Only a run whose registry holds a tool taking paths (`glob_tool`, `grep_tool`, `file_write_tool`, `file_edit_tool`, `bash_code_execute_tool`) gets it, read per call because the registry is filled after the chain is built: the fast-search mount carries `file_read_tool` alone, over spill files and uploads whose paths the messages state in full. | ✅ |
| `terminal_errors.py` | Core | The tool errors no retry can fix and their registration for the circuit breaker: `classify_terminal_error` (a typed search configuration or credential failure, whether one provider raised it or it is the context of the `AllQueriesFailedError` a chain or a batch of queries ended with; a browser launch failure → family-scoped `config_or_auth:*`), `is_search_config_or_auth_error` (whether an error is the search failure only the owner of the search configuration can fix; the replan middleware attributes the step to the configuration with it), `register_config_or_auth_error` (what the replan middleware files) and `register_terminal_error` (also the `network_blocked` / `sandbox_ro` a `ToolError` declares; what the executor's retry loop and the interceptor's error handler file). | ✅ |

| Submodule | Description |
|-----------|-------------|
| `completion/` | Finish gate, verification checklist, external evidence, deliverable write checks, execution-claim grounding, and per-turn evidence disclosure. See [completion/_ARCH.md](completion/_ARCH.md). |
| `approval/` | HITL approval queue, batch, scheduler. See [approval/_ARCH.md](approval/_ARCH.md). |
| `guardrails/` | Guardrail provider chain + GuardrailMiddleware. See [guardrails/_ARCH.md](guardrails/_ARCH.md). |
| `tooling/` | Single interception point for all tool calls: interceptor, executor, history hygiene, dangling-call repair, skill attenuation, and their guards/helpers. See [tooling/_ARCH.md](tooling/_ARCH.md). |
| `context_pipeline/` | Request-time context assembly and budget (compression intent, cache feedback, schema fingerprint). See [context_pipeline/_ARCH.md](context_pipeline/_ARCH.md). |
| `memory_context/` | User memory injection into model calls (`<user_memory_context>`, scope boundary, per-turn knowledge pack, telemetry). See [memory_context/_ARCH.md](memory_context/_ARCH.md). |
| `concurrency/` | Subagent semaphore limits and the tool conflict gate (concurrency-safe calls share, every other call runs alone, and conflicting calls of one model message start in the model's order). See [concurrency/_ARCH.md](concurrency/_ARCH.md). |
| `security/` | Security enforcement middleware: boundary rules injection + eight-layer guardrail defense. See [security/_ARCH.md](security/_ARCH.md). |

## Key Dependencies

- `agent/context_management/` — context pipeline processors
- `agent/security/` — tool result validation, guards
- `infra`
- `observability`
- `toolkits`
- `utils`
