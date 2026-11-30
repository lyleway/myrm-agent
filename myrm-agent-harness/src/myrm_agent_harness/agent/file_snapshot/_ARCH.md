# file_snapshot/

## Overview
Workspace file versioning and rollback subsystem. Provides transparent file-level snapshots before file-mutating operations, enabling rollback to any previous state.

## File & Submodule Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| __init__.py | Package | Exports FileSnapshotProtocol, stores, factory, types, restore_inbox. | — |
| types.py | Types | SnapshotTrigger enum (only the triggers a producer reports, among them `turn_start`, the restore point taken as a turn begins; `from_stored` reads a stored value this version does not know as `manual`, so an older or newer snapshot is never hidden), FileSnapshotInfo, FileChange, FileDiff, RestoreResult dataclasses. | ✅ |
| protocols.py | Protocol | FileSnapshotProtocol — runtime_checkable Protocol for snapshot operations. | ✅ |
| shadow_git_store.py | Implementation | ShadowGitSnapshotStore — shared bare repo with env-variable isolation (GIT_DIR, GIT_WORK_TREE, GIT_INDEX_FILE). Preferred. | ✅ |
| shadow_git_maintenance.py | Mixin | ShadowGitMaintenance — first-use creation of the shared bare repo (`DEFAULT_EXCLUDES`, one initializer at a time), auto-pruning, orphan detection, repair, oversized workspace validation, project-commit lookup. `drop_unstorable_from_index` clears credential paths and oversized files from the staged index, so `git add --all` cannot commit a secret into the shadow repository. The workspace walk behind the file-count limit and the stat pass over the staged index run in worker threads, so a snapshot taken at the start of every turn never holds the event loop. | ✅ |
| local_store.py | Implementation | LocalFileSnapshotStore — file copy + JSON manifest (listing reads each manifest's trigger through `SnapshotTrigger.from_stored`, so a manifest naming an unknown trigger still lists and still gets cleaned up). Fallback when git is absent (the server's container runtime images install no git, so there it is the store in use). The copy walk and the diff walk both skip credential paths via `core.security.path::is_sensitive_file`, so a snapshot never carries a secret out of the workspace and a credential does not read as a newly added file. A workspace that has not changed since the latest snapshot yields that snapshot instead of a copy, and the file work of taking, restoring, diffing, listing, deleting and cleaning up snapshots runs in worker threads. | ✅ |
| local_store_files.py | Helper | The blocking file work of the file-copy store: `scan_workspace` (the files a snapshot holds, with the size and mtime each has now), `unchanged_since` (whether a scan equals the tree a stored manifest describes; a file written within 2 s of the snapshot never counts as unchanged, because an equal timestamp proves nothing for it), `changes_since` (deleted, modified and added files against a manifest), `copy_back` (the files a snapshot holds put back over the workspace's, with the count restored before an error), `DEFAULT_EXCLUDES` and `MAX_FILE_SIZE`. Synchronous and thread-safe; the store runs it through `asyncio.to_thread`. | ✅ |
| factory.py | Factory | create_file_snapshot_store() — auto-selects Shadow Git or Local File based on git availability; callers that arrive together share one instance. | ✅ |
| restore_inbox.py | Notification | In-process deque inbox. Server pushes restore events; agent_runtime drains them as HumanMessage on next turn. | ✅ |
| sealed_io.py | Core I/O | Atomic write (temp+fsync+replace), SHA-256 integrity sealing, and .corrupted/ quarantine isolation. | ✅ |
## Key Dependencies

- `utils.logger_utils`
- `infra.data_dir` (state root of both snapshot stores)
- stdlib: hashlib, json, shutil, uuid, os, time, asyncio, re
- External: git CLI (optional — fallback to LocalFileSnapshotStore when absent)

## Key Design Decisions

- **Shadow Git over direct git**: Uses GIT_DIR + GIT_WORK_TREE + GIT_INDEX_FILE to isolate from user repos. Never touches user's .git, .gitignore, or git config.
- **Single shared bare repo**: Content-addressable deduplication across projects and turns. Storage path: `<state root>/file_snapshots/store/`.
- **Per-project isolation**: Each project gets its own ref (`refs/myrm/<hash>`) and index file.
- **Git plumbing commands**: write-tree + commit-tree + update-ref for precise control, bypassing hooks.
- **Full env isolation**: GIT_CONFIG_GLOBAL=/dev/null + GIT_CONFIG_SYSTEM=/dev/null prevents gpgsign and hook interference. `_bare_env()` strips residual GIT_WORK_TREE/GIT_INDEX_FILE to prevent cross-contamination when host process has git env vars set.
- **State-root path derivation**: All storage paths derive from `infra.data_dir::resolve_data_dir()` (`MYRM_DATA_DIR`, default `~/.myrm`), compatible with SaaS persistent volumes; the file-copy fallback lives in `<state root>/file_snapshots/local/`.
- **Auto-maintenance**: Orphan detection, dual-layer pruning (per-project + global size cap), git gc.
- **Factory pattern**: create_file_snapshot_store() auto-detects git and caches the result.
- **Serialized first use**: the API, a chat turn and the airbag reach the store on first use, often together. The factory builds one store for all of them, and the store lets one caller run `git init --bare` while the rest wait: two concurrent runs into one directory fail copying the git templates, and a caller that sees `HEAD` early would run git against a half-configured repo. The guard is per process; two processes sharing one state root are not coordinated.
- **Max file size**: 10MB per file to avoid snapshotting large binaries.
- **Max file count**: 50,000 files per workspace to prevent timeouts on oversized directories.
- **Runtime excludes**: `.agent/` (artifact vault) and `.myrm/` (workspace runtime metadata) are excluded from shadow git and local snapshots.
- **Structured commit messages**: Metadata stored as key=value in commit body for reliable parsing.
- **Maintenance mixin separation**: First-use setup of the bare repo, pruning, repair, and validation logic lives in the ShadowGitMaintenance mixin that ShadowGitSnapshotStore inherits.
- **No-change skip**: a snapshot is taken at the start of every agent turn, so a store answers an unchanged workspace with the latest snapshot's id instead of storing the same state again (otherwise a run of turns that edit nothing would push the restore points that matter out of the retained ones). Shadow git checks `git diff-index --cached --quiet`; the file-copy store compares a scan with the latest manifest (`local_store_files.unchanged_since`: the same files, the same size and mtime for each, none written within 2 s of the snapshot, since an equal timestamp proves nothing for it). The manifest keeps the size and mtime the scan saw, so a file written while the snapshot is copied reads as changed at the next one.
- **Worker threads**: every walk or copy of a workspace (the git store's file-count walk and index stat pass, all of the file-copy store's file work) runs through `asyncio.to_thread`: the server's event loop streams every chat at once, and a walk of a workspace of thousands of files must not hold it.
- **CAS concurrency safety**: `git update-ref ref new old` prevents concurrent snapshot overwrites.
- **Restore context injection**: `restore_inbox.py` bridges the server restore API and agent_runtime. After GUI rollback, a notification is pushed to the in-process deque; agent_runtime drains it as a HumanMessage at the end of the messages list (preserving prompt cache prefix). 600s TTL auto-expires stale notifications.
- **External effect detection**: `toolkits/code_execution/security/external_effect_detector.py` classifies bash commands that produce state changes file-rollback cannot undo (DB mutations, container/cloud ops, HTTP writes, published code); the local executor hands the categories to the execution interceptor. Stored as `metadata.external_effects` in commit trailers. Frontend shows a warning badge; Agent receives warning in restore notification (categories mapped to plain-language labels before injection).
