# executors/

## Overview
Executors module for Agent-in-Sandbox mode.

## File & Submodule Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| __init__.py | Package | Executors module for Agent-in-Sandbox mode. | — |
| base.py | Core | Code executor base classes: `CodeExecutor` (`metrics`: a read-only view of the executor's own `ExecutionMetrics`, which a middleware forwards instead of replacing; `warm_up()`: optional background preparation started before the first execution; `validate_bash_command`: the path and host verdict a foreground command and a background job share, allowing everything by default). It mixes in the default file operations of `file_ops_defaults.py`. Whoever builds an executor closes it: the session-keyed stash only looks executors up, so `clear_stashed_executor` drops an entry without closing anything, and `close_executor_in_background` closes one on the running loop without waiting. | ✅ |
| file_ops_defaults.py | Core | `FileOpsDefaults`, the default file operations `CodeExecutor` mixes in, each run as a shell command through `execute_bash` unless the executor does it natively (`LocalFileOpsMixin` overrides them): reads, writes (atomic replace contract), delete, `file_exists`, `is_dir`, `file_size` (regular-file size without reading content; refuses directories, FIFOs, devices and sockets), listing, and `resolve_path`, which first refuses a network share or NT-namespace spelling on its text, then reads a leading `~` as the user's home (`expand_home`) like the permission engine does, then confines to the workspace plus granted directories. | ✅ |
| granted_roots.py | Core | `granted_root_containing` / `refuse_write_into_readonly_grant`: the executor's boundary is the workspace plus the directories granted for this run (declared, remembered for the session, or opened once by an approved call; `reachable_access_roots()`), the most specific root deciding and a writable one winning a tie, each root compared as stored against the target's real path (a link swapped into a root's place does not widen it); a write into a directory granted read-only is refused (workspace paths never are), by `LocalFileOpsMixin._guard_write` (every mutation) and by the base class's shell-based writes. | ✅ |
| gunzip.py | Core | `gunzip_bounded`: transparent `.gz` text reads decompress at most `MAX_GUNZIP_BYTES`, so one read cannot exhaust memory whatever the compression ratio. | ✅ |
| middleware.py | Core | `CodeExecutorMiddleware`: decorator that forwards every executor operation to an inner executor; a new `CodeExecutor` operation must be forwarded here too. Its `metrics` is the inner executor's own object, so wrapping an executor that has run commands keeps its counters. | ✅ |
| error_hints.py | Core | `generate_error_hint`: the next step a failed execution carries, built from its error category and error text (the pip package behind a missing module, the missing command, a read-only mount, a blocked network); `models.py` classifies the failure, this module words the hint. | ✅ |
| execution_evidence.py | Core | Per-scope record that a process was actually launched; the verifier's PASS gate reads it. | ✅ |
| mcp_config.py | Core | `MCPConfigItem` (one MCP server a script run can call, including its `execute_timeout`, which the host uses to size the script's time; unusable values fall back to the default `MCPConfig` applies, pinned by test). | ✅ |
| models.py | Core | Data models for code execution (`ExecutionContext.cancel_token`: set only by agent-facing tool calls, so goal verification and housekeeping runs are not cut by a stop; `ExecutionResult` scrubs stdout/stderr, except that marker-shaped MCP call spans in stdout pass through verbatim, see `common/mcp_markers.py`, and ends each stretch of program output (an MCP marker ends one) outside any private key (`close_open_key`), so what the tool puts behind the output (the stderr section, the exit code, the footer of an evicted output) is not masked as the rest of a key the program left open; a failed result gets its category from `classify_execution_error` and its hint from `error_hints.py`. The category comes from the exit code, else from the output lines that start at the margin, so the source lines of a traceback decide nothing; `network_blocked` is ruled out when the result's `network_open` says the sandbox let the network through, since a refused connection is then an ordinary failure). | ✅ |
| shell_file_transfer.py | Core | Chunked byte-exact file read (hex via `dd` + `od`) and write (base64) for shell-only executors, immune to stdout truncation and scrubbing. | ✅ |
| test_executor.py | Core | Subprocess-based test execution for skill evolution TDE. | ✅ |

| Submodule | Description |
|-----------|-------------|
| common/ | Common executor components. |
| local/ | Local executor module with native pathlib I/O and atomic write overrides. |

## Key Dependencies

- `core`
