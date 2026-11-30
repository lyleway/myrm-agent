# core/

## Overview
Text Editor core business logic module.

## File & Submodule Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| __init__.py | Package | Text Editor core business logic module. | — |
| archive_restore_guard.py | Core | Archive restore read guard. Blocks oversized full archive restores before loading contents, formats structured blocked payloads, and parses that payload for runtime status events. | ✅ |
| batch_str_replace.py | Core | Batch str-replace engine. In-memory sequential apply with overlap precheck before single disk write. An `old_str` matches the file's own text, exactly or apart from whitespace, indentation and escapes (`CONTENT_PRESERVING_MIN_CONFIDENCE`); a block that only shares its first and last line is refused with the closest real lines shown, so an edit never replaces lines the caller did not write. Matching runs on LF text and the file's own line endings are written back, so a multi-line `old_str` written with LF matches a CRLF file and the file stays CRLF. An edit that cannot be applied raises `EditMatchError` with a `kind` (`not_found`, `ambiguous`, `overlap`), which `file_edit_tool` maps to the hint the model gets. | ✅ |
| file_conflict_guard.py | Core | File edit conflict guard. Calculates affected line ranges and blocks overlapping concurrent subagent edits. | ✅ |
| file_path_lock_manager.py | Core | Per-path asyncio lock manager for write serialization (canonical realpath+normcase identity; same file aliases serialize, disjoint paths parallel). | ✅ |
| file_operation_service.py | Core | File operation service: dispatches VIEW to `FileViewService` and runs CREATE / STR_REPLACE under the per-path lock; CREATE only creates (an existing path is refused in validation) and notifies created; Office text-write warnings on CREATE, vault markdown FM preserve + Office warnings on STR_REPLACE; anchors CAS version checks with edit target candidates for centered conflict rebasing; appends the Auto-Verify report (soft linter diagnostics, the write is kept) to both. | ✅ |
| file_view_service.py | Core | VIEW operation: bounded-concurrency reads of files (optionally a line range) and directory listings; archive context reads enforce session ownership, pre-read full-restore budgets, range-aware restore budgets, and structured blocked payloads before exposing content; every read of a file, whole or by line range, records the hash of the whole file with the integrity guard. | ✅ |
| operation_context.py | Core | Provides OperationType, ViewRange, OperationContext. | ✅ |
| read_semaphore.py | Core | Event-loop scoped read semaphore registry for concurrent file read limits. | ✅ |
| result_formatter.py | Core | Provides FileContent, DirectoryListing, ResultFormatter. A line over the per-line cap is clamped with a marker, except in a file the context guard parked (see `parked_file_view.py`), where it is split into rows and a one-line notice says row numbers then count rows. The view shows the lines of the text whatever ends them (LF, CRLF or a bare CR, as the `preview` and `stream` readers do) and no carriage return, so a clamp counts text only and a CR-only file can be read by line range; the `FileContent.lines` handed in keep the raw endings, which the integrity hash and the edit pipeline need. | ✅ |
| file_integrity_guard.py | Core | File integrity guard. Read-before-write gate (hard reject) and content-hash version gate with two-tier anchor locator (exact match + signature line fallback) and candidate sequence support for context-centered self-healing preview payload on external modification; advances known hash on conflict rejection to eliminate infinite CAS rejection loops and guarantee 1-turn direct rebase. Agent-aware with per-agent tracking. One guard per executor, held weakly by the executor itself, so it is released with the executor and a new executor never inherits the records of a dead one. A line-range read records the hash of the whole file like a full read, so an edit right after it needs no second read; a preview or stream read records nothing. Masked write-back gate (`raise_if_masked_writeback`) refuses an edit whose new content carries a mask the redactor shows in place of a secret (`api_key: sk-pro...7890`, `DB_PASSWORD=***`) more often than the file does, because text copied from a masked read would otherwise replace the real value with the mask; fragments carry the words around the mask so `...args` or `***bold***` stay writable. `raise_if_integrity_rejection` raises the read and version rejections as ToolError for both write paths. | ✅ |
| file_activity_tracker.py | Core | File activity tracker. Line-level conflict detection for concurrent subagent file operations. | ✅ |
| file_edit_normalizer.py | Util | LLM input normalizer for file_edit_tool legacy flat fields（`normalize_edits_payload`、`merge_edits_for_diff`）；`FLAT_EDIT_KEYS` lists every spelling of an edit's two texts it reads, which `file_edit_tool` does not report as unsupported arguments | ✅ |
| file_read/ | Submodule | `file_read_tool` execution: multimodal blocks, text pages, truncation, outlines and read-scope guards (`multimodal.py`, `text_paths.py`, `truncation.py`, `outline.py`, `scope.py`). | ✅ |
| parked_file_view.py | Internal | View rules for a long text the context guard parked in `.myrm/pastes` or `.myrm/spillover`: `is_parked_path` (normalised-path test), `wrap_long_lines` (split a long line into rows after redacting it, so a secret cannot straddle a row boundary and escape the tool-output redaction), `wrapped_rows_notice`, `page_token_budget` (tokens in one page: 20,000, or a tenth of the model's window, at least 2,000, when the run reports a window of 65,536 or less), `parked_page_chars` (the characters of a page of that many tokens instead of the 10,000-character code-file page; only the window that becomes the page is measured). Every other file keeps the code-file read caps. | ✅ |
| mcp_read_next_step_hint.py | Util | One-shot MCP workflow reminder appended after batch-read of function docs | ✅ |

## Key Dependencies

- `backends`
- `toolkits`
- `utils`
