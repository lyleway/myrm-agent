"""Text-path reads for file_read_tool: preview, stream and paged full reads, plus the structure outline.

[INPUT]
- core.file_operation_service::FileOperationService (POS: file operation service)
- core.operation_context::OperationContext, OperationType (POS: file operation context)
- core.parked_file_view::is_parked_path, page_token_budget, parked_page_chars (POS: page size of parked text)
- agent.context_management.context::AgentContext, extract_context_from_runnable_config (POS: the run's window)
- agent.context_management.infra.archive_reference::is_context_archive_path (POS: the test for a compacted context archive path)
- agent.security.redact::redact_file_text (POS: per-file redaction: source files mask name-based assignments only on lines with a string literal)
- core.result_formatter::clamp_line (POS: per-line clamp)
- file_read.truncation::truncate_file_output (POS: output truncation)
- file_read.outline::extract_file_outline (POS: structure-mode outline)
- streaming::read_file_chunked, read_file_preview (POS: large-file streaming reader)
- constants::MAX_RANGED_READ_SIZE_BYTES (POS: the size past which a read falls back to preview)
- core.security.tool_registry::strip_read_range (POS: the file path of a path argument, without its ``:START-END`` range)
- validators.path_validator::PathValidator (POS: traversal, symlink, dangerous- and device-path gate the file service applies)
- core.security.ocap.guard::enforce_capability_access (POS: capability scope of the running spawn)

[OUTPUT]
- process_text_paths: streaming/preview/all text path reads and, for ``parse_mode='structure'``, the symbol or heading
  outline of each path; every part is redacted as its path's file type is

[POS]
Text read execution for file_read_tool; multimodal.py delegates its text paths and structure outlines here, so a text
path reads the same whether or not the call also reads media. What ``process_text_paths`` returns is already
redacted, so no caller can show a text path unredacted.
``preview`` and ``stream`` open files themselves, so they pass the service's path gate and the spawn's capability
scope first; a refused path is read through the service, which words the refusal exactly as it does for ``all``.
Neither records a read for the edit gate: a file the model saw only through them is edited after a read through the
service. A path with a range (the lines of a file, the entries of a directory) and archived context
(``.context/<session>/compacted/``) are read through the service whatever the mode: the direct readers open whole
files, and an archive's session-ownership and restore-budget guards live in the service. Any other colon in a path is
part of its file name.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import TYPE_CHECKING

from langchain_core.runnables import RunnableConfig

from myrm_agent_harness.agent.config import DEFAULT_FILE_IO_CONFIG
from myrm_agent_harness.agent.context_management.context import AgentContext, extract_context_from_runnable_config
from myrm_agent_harness.agent.context_management.infra.archive_reference import is_context_archive_path
from myrm_agent_harness.agent.security.redact import redact_file_text
from myrm_agent_harness.core.security.ocap.guard import enforce_capability_access
from myrm_agent_harness.core.security.ocap.types import CapabilityAction
from myrm_agent_harness.core.security.tool_registry import strip_read_range

from ...constants import MAX_RANGED_READ_SIZE_BYTES
from ...streaming import read_file_chunked, read_file_preview
from ...validators.path_validator import PathValidator
from ..file_operation_service import FileOperationService
from ..operation_context import OperationContext, OperationType
from ..parked_file_view import is_parked_path, page_token_budget, parked_page_chars
from ..result_formatter import clamp_line
from .outline import extract_file_outline
from .truncation import truncate_file_output

if TYPE_CHECKING:
    from myrm_agent_harness.backends.skills.types import SkillMetadata
    from myrm_agent_harness.toolkits.code_execution.executors.base import CodeExecutor

logger = logging.getLogger(__name__)

# The outline is bounded by ``_OUTLINE_MAX_SYMBOLS``, not by the page cap that bounds what a read shows the model, so
# it is built from the file as the service renders it. Only the scan itself is capped, and the outline says where.
_STRUCTURE_READ_MAX_LINES = 5000
_OUTLINE_MAX_SYMBOLS = 100
# A line of a file as the service renders it, behind its line number: even a blank line of a blank file has one. What
# the service says about a path that shows no file (missing, a directory, an archive the guards refused) has none.
_NUMBERED_LINE = re.compile(r"^[ \t]*\d+\|", re.MULTILINE)
# The first line past the scan that has text. Blank lines hold no symbol: a file that only trails off in them was
# scanned whole.
_UNSCANNED_TEXT_LINE = re.compile(r"^[ \t]*(\d+)\|[ \t]*\S", re.MULTILINE)

# Characters ``stream`` reads per page token before it measures the page: enough that even sparse text (blanks,
# one-character tokens) fills a page, and far below the size of the files ``stream`` exists for.
_STREAM_READ_CHARS_PER_PAGE_TOKEN = 8


async def _dispatch_truncation_event(
    meta: dict[str, object],
    *,
    tool: str,
    config: RunnableConfig,
) -> None:
    from myrm_agent_harness.utils.event_utils import dispatch_custom_event

    await dispatch_custom_event(
        "agent_status",
        {"event": "tool_truncated", "tool": tool, "metadata": meta},
        config=config,
    )


def _clamp_multiline(text: str, max_line_length: int | None) -> str:
    """Apply per-line clamp to raw (non-gutter) text on display only.

    Preview/stream branches bypass ``ResultFormatter``, so clamp each line here
    to keep a minified/wide line from blowing the context budget in any read
    mode. Never touches the file on disk, so read/version hashes stay intact.
    """
    if max_line_length is None or not text:
        return text
    lines = text.split("\n")
    return "\n".join(clamp_line(line, max_line_length) for line in lines)


def _context_window_tokens(config: RunnableConfig) -> int | None:
    """The model's context window as the run reports it, ``None`` when it reports none."""
    return AgentContext.from_dict(extract_context_from_runnable_config(config)).max_context_tokens


async def _view_text(
    path_str: str,
    executor: CodeExecutor | None,
    skills: list[SkillMetadata] | None,
    reason: str | None,
) -> str:
    """What the file service renders for one path: the line-numbered text, before any page cap."""
    op_context = OperationContext(
        operation=OperationType.VIEW,
        executor=executor,
        skills=skills or [],
        paths=[path_str],
        reason=reason,
    )
    return await FileOperationService(op_context).execute()


async def _read_via_service(
    path_str: str,
    executor: CodeExecutor | None,
    skills: list[SkillMetadata] | None,
    reason: str | None,
    *,
    is_dir: bool = False,
    config: RunnableConfig,
    max_lines: int | None = None,
) -> str:
    raw_out = await _view_text(path_str, executor, skills, reason)
    if max_lines is None:
        max_lines = DEFAULT_FILE_IO_CONFIG.max_read_lines
    # The hint appends its own ``:<line>-``; the requested range must not ride along (``doc.md:254-:506-``).
    hint_path = path_str if is_dir else strip_read_range(path_str)
    max_chars = DEFAULT_FILE_IO_CONFIG.max_read_chars
    # Text the context guard parked is read in pages sized in o200k tokens by the model's window, not the char cap.
    if not is_dir and is_parked_path(hint_path):
        max_chars = parked_page_chars(raw_out, page_token_budget(_context_window_tokens(config)))
    truncated_text, was_truncated, meta = truncate_file_output(
        raw_out,
        max_chars=max_chars,
        is_dir=is_dir,
        path_str=hint_path,
        max_lines=max_lines,
    )
    if was_truncated:
        await _dispatch_truncation_event(meta, tool="file_read" if not is_dir else "list_dir", config=config)
    return truncated_text


async def _read_stream_page(path: Path, display_path: str, *, config: RunnableConfig) -> str:
    """The first page of a file read in ``stream`` mode, and how to read on from it.

    A file past the plain read limit cannot go to the model whole: it overflows any window and freezes the agent
    while it is read and redacted. The page is sized like a parked paste's page, by the model's window, and ends
    on a whole line; the line-range syntax reads the rest.
    """
    page_tokens = page_token_budget(_context_window_tokens(config))
    read_cap = page_tokens * _STREAM_READ_CHARS_PER_PAGE_TOKEN
    sample = await read_file_chunked(path, max_chars=read_cap)
    page_chars = parked_page_chars(sample, page_tokens)
    continues = len(sample) > read_cap or page_chars < len(sample)
    page = sample[:page_chars]
    if continues and "\n" in page:
        page = page[: page.rfind("\n")]
    text = _clamp_multiline(page, DEFAULT_FILE_IO_CONFIG.max_read_line_length)
    if not continues:
        return text
    if "\n" not in page:
        return (
            f"{text}\n\n... (file continues; its first line alone fills a page. "
            "Search it with grep_tool or read pieces with shell commands.)"
        )
    shown = page.count("\n") + 1
    return (
        f"{text}\n\n... (file continues, showing the first {shown:,} lines)\n\n"
        f"Tip: File is large. Use line range syntax to read the next lines: '{display_path}:{shown + 1}-{shown + 1000}'"
    )


async def _direct_read_admitted(
    opened: Path,
    executor: CodeExecutor,
    skills: list[SkillMetadata] | None,
    reason: str | None,
) -> bool:
    """Whether ``preview``/``stream`` may open ``opened`` themselves.

    They skip the file service, so they answer to the gates it applies to a read: the path validator (traversal,
    symlinks, dangerous and device paths) and the capability scope of a sub-agent. The workspace boundary is not
    one of them: a directory the user granted lies outside it and stays readable here.
    """
    try:
        root = Path(executor.workspace_path)
        # A symlink above the workspace is the user's own layout; only links below it are judged.
        judged = root.resolve() / opened.relative_to(root) if opened.is_relative_to(root) else opened
        enforce_capability_access(CapabilityAction.READ, str(opened))
        await PathValidator().validate(
            OperationContext(
                operation=OperationType.VIEW,
                executor=executor,
                skills=skills or [],
                paths=[str(judged)],
                reason=reason,
            ),
            str(judged),
        )
    except (PermissionError, ValueError, RuntimeError) as exc:
        logger.warning("Direct read of %s refused: %s", opened, exc)
        return False
    return True


async def _read_structure_outline(
    path_str: str,
    executor: CodeExecutor | None,
    skills: list[SkillMetadata] | None,
    reason: str | None,
) -> str:
    """The symbol or heading outline of one text path, with line ranges.

    Built from the file as the service renders it, not from the page a read would show: the page cap would end the
    outline a few hundred lines in without a word. Past ``_STRUCTURE_READ_MAX_LINES`` the scan stops, and the outline
    names the line it stopped at and how to read on.

    A path that shows no file line has nothing to outline: a missing path, a directory or an archive the guards refused
    is answered with what the service said, as every other read answers it, not with an outline of nothing.
    """
    base_path_str = strip_read_range(path_str)
    viewed = await _view_text(path_str, executor, skills, reason)
    if _NUMBERED_LINE.search(viewed) is None:
        return viewed
    # ``maxsplit`` leaves everything past the scanned lines in one last piece: no per-line work on a long tail.
    lines = viewed.split("\n", _STRUCTURE_READ_MAX_LINES)
    outline = extract_file_outline(
        "\n".join(lines[:_STRUCTURE_READ_MAX_LINES]), base_path_str, max_symbols=_OUTLINE_MAX_SYMBOLS
    )
    if not outline:
        outline = f"[DOCUMENT STRUCTURE OUTLINE: {base_path_str}]:\n  (No structural symbols detected)"
    tail = lines[_STRUCTURE_READ_MAX_LINES:]
    unscanned = _UNSCANNED_TEXT_LINE.search(tail[0]) if tail else None
    if unscanned is None:
        return outline
    next_line = int(unscanned.group(1))
    return (
        f"{outline}\n  (The outline stops at line {next_line - 1}; the file continues. "
        f"Read on with '{base_path_str}:{next_line}-'.)"
    )


async def process_text_paths(
    text_paths: list[str],
    executor: CodeExecutor | None,
    skills: list[SkillMetadata] | None,
    reason: str | None,
    mode: str,
    *,
    config: RunnableConfig,
    parse_mode: str | None = None,
) -> list[str]:
    """Read plain text paths with preview/stream/all modes and truncation, each part redacted as its path's type is.

    A source file keeps code that only names credentials readable. Every branch below appends exactly one part per
    path, in path order, which the redaction pairs back to its path.
    """
    max_lines = DEFAULT_FILE_IO_CONFIG.max_read_lines
    text_content_parts: list[str] = []

    for path_str in text_paths:
        base_path_str = strip_read_range(path_str)

        if parse_mode == "structure":
            text_content_parts.append(await _read_structure_outline(path_str, executor, skills, reason))
            continue

        # Only the service parses a line range and enforces the session and budget guards of archived context, so
        # neither is read directly.
        if base_path_str != path_str or is_context_archive_path(path_str) or not executor:
            text_content_parts.append(
                await _read_via_service(path_str, executor, skills, reason, config=config, max_lines=max_lines)
            )
            continue

        try:
            if base_path_str.startswith("/mcp/"):
                text_content_parts.append(
                    await _read_via_service(path_str, executor, skills, reason, config=config, max_lines=max_lines)
                )
                continue

            workspace_path = Path(base_path_str)
            if not workspace_path.is_absolute():
                cwd = Path(executor.workspace_path) if executor else Path.cwd()
                workspace_path = cwd / workspace_path

            if not workspace_path.exists() or workspace_path.is_dir():
                text_content_parts.append(
                    await _read_via_service(
                        path_str,
                        executor,
                        skills,
                        reason,
                        is_dir=workspace_path.is_dir(),
                        config=config,
                        max_lines=max_lines,
                    )
                )
                continue

            file_size = workspace_path.stat().st_size
            # preview and stream bypass the page cap and clamp long lines: a parked paste is always read as pages.
            effective_mode = "all" if is_parked_path(base_path_str) else mode
            if file_size > MAX_RANGED_READ_SIZE_BYTES and effective_mode == "all":
                effective_mode = "preview"
                logger.warning(
                    "File %s is %.1fMB (>%dMB). Auto-fallback to preview mode to prevent OOM.",
                    base_path_str,
                    file_size / (1024 * 1024),
                    MAX_RANGED_READ_SIZE_BYTES // (1024 * 1024),
                )

            if effective_mode != "all" and not await _direct_read_admitted(workspace_path, executor, skills, reason):
                effective_mode = "all"

            if effective_mode == "preview":
                content = await read_file_preview(workspace_path)
                content = _clamp_multiline(content, DEFAULT_FILE_IO_CONFIG.max_read_line_length)
                text_content_parts.append(f"=== {base_path_str} (preview mode) ===\n{content}")
            elif effective_mode == "stream":
                content = await _read_stream_page(workspace_path, base_path_str, config=config)
                text_content_parts.append(f"=== {base_path_str} ===\n{content}")
            else:
                text_content_parts.append(
                    await _read_via_service(path_str, executor, skills, reason, config=config, max_lines=max_lines)
                )

        except Exception as e:
            logger.exception("Error processing %s with mode=%s: %s", path_str, mode, e)
            text_content_parts.append(
                await _read_via_service(path_str, executor, skills, reason, config=config, max_lines=max_lines)
            )

    return [
        redact_file_text(strip_read_range(path), part)
        for path, part in zip(text_paths, text_content_parts, strict=True)
    ]
