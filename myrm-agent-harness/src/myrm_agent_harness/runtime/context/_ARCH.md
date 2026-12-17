# context/

## Overview
Context lifecycle management — cleanup, config, metrics, tracking, reading, offload.

## File & Submodule Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| __init__.py | Package | Context lifecycle management — cleanup, config, metrics, tracking, reading, offload. | — |
| archive_restore_action.py | Core | Typed GUI/server archive restore action contract: validates current-session archive path, explicit line range and restore budget, then streams the requested range into bounded XML context for the next Agent turn and returns UI-safe restore result metadata; late line ranges build/reuse a sparse byte-offset sidecar so repeated restores do not rescan from file start. | ✅ |
| archive_store.py | Core | Session-scoped content-addressed archive storage for retry-safe tool-result offload reuse, atomic payload/metadata writes, restore-map sidecar generation/self-healing, and metadata/payload hash validation before reuse. | ✅ |
| cleanup.py | Core | Context file cleanup with a single retention window (`CONTEXT_RETENTION_DAYS`, 14 days): a file survives while the access tracker recorded a read, or its modification time, falls inside the window. The context root is read at call time because local development rebinds it at startup. | ✅ |
| cleanup_ops.py | Core | Cleanup entrypoints: the orphan sweeps (async honouring recorded reads, local by modification time) and `remove_session_context` (the directory and access records a deleted session left in the context root; the directory name is a lossy key of the id, so only an id that is its own key loses its directory, together with the files of every other id that shares the key, while `system` (host state) and `default` (the key of every id without one) lose neither directory nor records). The context root keeps a session's files until they age out or, for an id that is its own key, the session is deleted; a turn or an agent teardown never removes them. | ✅ |
| cleanup_task.py | Core | Background task: periodically clean up orphaned context files. A pass removes `<workspace>/.context/<id>` as a whole once the directory's own modification time is older than `max_age_days`; a file written into a subdirectory does not change that time, so before a pass is pointed at context directories that are in use (another layout or root) it must judge by file age, as `cleanup.py` does, or it deletes files that are still being read. | ✅ |
| context_branches.py | Core | Volume-backed snapshot branch manifest (`branches.json`); list/append/get by branch_id for GUI bookmark fork. | ✅ |
| file_access_tracker.py | Core | File access tracking system for context files; the default database path is `.file_access.db` in the context root in effect when the tracker is created; records keyed by exactly one session id are dropped by `delete_session_records` (the harness writers key by chat id, `default` when a snapshot has none). | ✅ |
| instance_metrics.py | Core | Context operation metrics for monitoring and observability. | ✅ |
| offload.py | Core | Context offload: persist full tool outputs and conversation snapshots through framework-neutral scope IDs, with lifecycle access tracking and cleanup entrypoint re-exports. | ✅ |
| restore_map_contract.py | Core | Shared restore-map schema v2 contract reader/writer for archive writers and restore guidance, including path normalization and line-range validation. | ✅ |
| restore_map_structures.py | Core | Restore-map structural indexing and UI-safe restore metadata construction: content indexes, source-tagged recommended ranges, range-source hints, and bounded content feature summaries. | ✅ |
| token_estimator.py | Core | Provides high-throughput, drift-free token estimation anchored on provider billing data for context management decisions. | ✅ |
| tracker_manager.py | Core | Generic singleton manager for tracker instances. | ✅ |
| transparent_reader.py | Core | Transparent decompression for context files. | ✅ |
| tree_state.py | Core | Branch-bound todo state: pure-function fold of the active message branch into the authoritative `TodoStore`, zero I/O; reads only the `plan` snapshot slot (`PLAN_SLOT_KEY`) of a message's `extra_data`, and the last snapshot on the branch wins whatever its revision (a deleted list restarts at 1), so message text and loose keys never become a plan. | ✅ |
| session/（子包） | Core | Session 级上下文生命周期子域：volume-backed 置顶文件注册表（跨压缩保留）、LangGraph checkpoint/message SSOT（rewind/truncate/edit-resend）。3 个 `session_*` 模块聚合于此，`session/__init__.py` 为聚合门面统一 re-export | ✅ |
| transcripts/（子包） | Core | 跨助手会话转录本纯净解析与连续性重锚子域：Claude Code / Codex CLI 会话流解析、沙箱工作区路径重锚（`/workspace`）与两阶段紧凑规约。5 个模块聚合于此，`transcripts/__init__.py` 为门面统一 re-export | ✅ |

## Key Dependencies

- `agent`
- `toolkits`
