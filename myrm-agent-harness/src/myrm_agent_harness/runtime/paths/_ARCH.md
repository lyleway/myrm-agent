# paths/

Execution path SSOT, context file read tracking and file compression utilities.

| File | Role |
| --- | --- |
| `__init__.py` | Package entrypoint |
| `execution_paths.py` | Persistent/context/memories roots derived from `MYRM_PERSISTENT_ROOT` (default `/persistent`) on every call, session context layout (`CONTEXT_SUBDIRS`: `compacted`, `scratchpad`, `snapshots`, `evicted`, `mcp_images`; the context retention task cleans every folder in it; `SYSTEM_CONTEXT_DIR` and `DEFAULT_SESSION_KEY` name the context-root directories that belong to no single session), path sanitizers (lossy: several inputs can share one segment) |
| `archive_paths.py` | Compacted tool-output archive paths: random and content-addressed outputs, metadata/restore-map sidecars, sidecar candidates for the path forms tools see |
| `access_tracking.py` | Records reads of context files for the current session so cleanup keeps files in use |
| `compression.py` | Generic file compression for storage optimization |
