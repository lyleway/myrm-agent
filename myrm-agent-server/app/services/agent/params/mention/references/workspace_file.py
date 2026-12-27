"""[INPUT]
- myrm_agent_harness.agent.security.path_security (POS: dangerous/sensitive path checks)
- ..context::MentionContext (POS: per-turn accumulation state)
- ..documents::_parse_document / _DOCUMENT_EXTENSIONS / _BINARY_EXTENSIONS / _BINARY_CONTENT_HINT / _BINARY_PROBE_BYTES / _is_binary_content (POS: Office parsing + file classification + binary probe and hint)
- ..workspace_path::resolve_workspace_path (POS: workspace-confined join + the workspace-relative name the model reads)
- ..xml (POS: XML fragment, inline budget primitives and the line-range hint)

[OUTPUT]
- _read_file_lines: read a whole file or a line range, stopping once a character limit is passed
- _workspace_file_part: render one workspace file as a mention fragment
- workspace_file_part: @file handler

[POS]
Workspace-file @ references. The handler refuses paths outside the workspace and sensitive files
before reading a single byte, never lets one file exceed the inline budget, and never reads more of a file than
that budget can hold: a workspace file has no size limit of its own, so the read, not the file, is what is bounded.
A file with a NUL byte among its first 8000 bytes is binary and gets the metadata block whatever its name, because a
text read of it yields replacement characters that cost tokens and carry no content.
The blocking work runs in a worker thread so a large read or a document parse does not stall the event loop.
"""

from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path
from typing import TextIO

from ...models import MentionReferenceRequest
from ..context import MentionContext
from ..documents import (
    _BINARY_CONTENT_HINT,
    _BINARY_EXTENSIONS,
    _BINARY_PROBE_BYTES,
    _DOCUMENT_EXTENSIONS,
    _is_binary_content,
    _parse_document,
)
from ..workspace_path import resolve_workspace_path
from ..xml import (
    _LINE_RANGE_HINT,
    _MENTION_MAX_INLINE_BYTES,
    _can_inline,
    _format_size,
    _xml_error,
    _xml_metadata,
    _xml_part,
)

logger = logging.getLogger(__name__)


# How much one read asks for. It bounds the memory of a read and does not change what is read.
_READ_PIECE_CHARS = 64 * 1024


def _past_newline(text: str, count: int) -> int:
    """Index just past the ``count``-th newline of ``text``, which must hold that many."""
    index = -1
    for _ in range(count):
        index = text.index("\n", index + 1)
    return index + 1


def _read_line_range(f: TextIO, first: int, last: int | None, cap: int) -> str:
    """Lines ``first`` up to ``last`` (0-based, ``last`` excluded; ``None`` reads to the end), at most ``cap`` characters.

    ``cap`` follows the stream convention: a negative value reads without limit. The text is read in pieces whose
    newlines are counted, so the lines before ``first`` are passed without being kept and a line is held in memory
    only as far as the selection keeps it, however long the line is.
    """
    to_pass = first  # line ends that still precede the selection
    to_take = None if last is None else last - first  # line ends the selection still has to run through
    pieces: list[str] = []
    kept = 0
    while piece := f.read(_READ_PIECE_CHARS):
        if to_pass:
            ends = piece.count("\n")
            if ends < to_pass:
                to_pass -= ends
                continue
            piece = piece[_past_newline(piece, to_pass) :]
            to_pass = 0
        done = False
        if to_take is not None:
            ends = piece.count("\n")
            if ends >= to_take:
                piece = piece[: _past_newline(piece, to_take)]
                done = True
            else:
                to_take -= ends
        if cap >= 0 and kept + len(piece) >= cap:
            piece = piece[: cap - kept]
            done = True
        pieces.append(piece)
        kept += len(piece)
        if done:
            break
    return "".join(pieces)


def _read_file_lines(
    file_path: str,
    start_line: int | None,
    end_line: int | None,
    max_chars: int | None = None,
) -> str:
    """Read a whole file, or the lines ``start_line`` to ``end_line`` of it.

    Args:
        file_path: Absolute path to the file
        start_line: Starting line number (1-indexed), None for full file
        end_line: Ending line number (1-indexed, inclusive), None or 0 to read to the last line
        max_chars: Stop reading once the selection holds more than this many characters. The result is then at most
            ``max_chars + 1`` characters long, and a result longer than ``max_chars`` means the selection did not
            fit. Time and memory depend on this limit, not on the file size or on how long a line is.

    Returns:
        File content or specified line range
    """
    # The one character past the limit is what tells a selection that fits exactly from one that does not.
    cap = -1 if max_chars is None else max_chars + 1
    with open(file_path, encoding="utf-8", errors="replace") as f:
        if start_line is None:
            return f.read(cap)
        first = max(0, start_line - 1)
        if end_line and end_line <= first:
            return ""
        return _read_line_range(f, first, end_line or None, cap)


def _is_binary_file(abs_path: str) -> bool:
    with open(abs_path, "rb") as f:
        return _is_binary_content(f.read(_BINARY_PROBE_BYTES))


def _binary_part(display_path: str, size_bytes: int) -> tuple[str, int]:
    message = f"Binary file ({_format_size(size_bytes)}), not inlined; {_BINARY_CONTENT_HINT}."
    return _xml_metadata(display_path, "binary", message), 0


def _workspace_file_part(
    abs_path: str,
    display_path: str,
    start_line: int | None,
    end_line: int | None,
    current_total_bytes: int,
) -> tuple[str, int]:
    from myrm_agent_harness.agent.security.path_security import (
        is_dangerous_path,
        is_sensitive_file,
    )

    if is_dangerous_path(abs_path) or is_sensitive_file(abs_path):
        return _xml_error(display_path, "access denied"), 0
    if not os.path.isfile(abs_path):
        return _xml_error(display_path, "file not found"), 0

    ext = Path(abs_path).suffix.lower()
    try:
        file_size = os.path.getsize(abs_path)
    except OSError:
        file_size = 0

    if ext in _BINARY_EXTENSIONS:
        return _binary_part(display_path, file_size)

    # Office documents are binary containers that get parsed, so the NUL probe below must not see them.
    if ext in _DOCUMENT_EXTENSIONS:
        if start_line is not None:
            return (
                _xml_error(display_path, "line range not supported for Office documents"),
                0,
            )
        content = _parse_document(abs_path, ext)
        if content:
            content_bytes = len(content.encode("utf-8"))
            if _can_inline(content_bytes, current_total_bytes):
                return _xml_part(display_path, "document", content), content_bytes
            return (
                _xml_metadata(
                    display_path,
                    "document",
                    f"Document too large ({_format_size(content_bytes)}), use file_read_tool to inspect if needed.",
                ),
                0,
            )
        return (
            _xml_metadata(
                display_path,
                "document",
                f"No extractable text ({_format_size(file_size)}), use file_read_tool to inspect if needed.",
            ),
            0,
        )

    try:
        if _is_binary_file(abs_path):
            return _binary_part(display_path, file_size)
        content = _read_file_lines(abs_path, start_line, end_line, _MENTION_MAX_INLINE_BYTES)
    except Exception as exc:
        logger.warning("Failed to read mentioned file %s: %s", display_path, exc)
        return _xml_error(display_path, "read failed"), 0

    content_bytes = len(content.encode("utf-8"))
    if _can_inline(content_bytes, current_total_bytes):
        line_range = f" lines {start_line}-{end_line or start_line}" if start_line else ""
        return _xml_part(display_path, f"text{line_range}", content), content_bytes
    # A selection longer than the per-file budget is cut off one character past it, so only the budget can be named.
    size = (
        f"over {_format_size(_MENTION_MAX_INLINE_BYTES)}"
        if len(content) > _MENTION_MAX_INLINE_BYTES
        else _format_size(content_bytes)
    )
    return _xml_metadata(display_path, "text", f"Content too large to inline ({size}), {_LINE_RANGE_HINT}."), 0


async def workspace_file_part(ref: MentionReferenceRequest, ctx: MentionContext) -> None:
    rel_path = ref.path
    if not rel_path:
        ctx.parts.append(_xml_error(ref.label or "@file", "missing path"))
        return
    try:
        abs_path, display_path = resolve_workspace_path(ctx.workspace_real, rel_path)
    except ValueError:
        ctx.parts.append(_xml_error(rel_path, "path outside workspace"))
        return
    part, consumed_bytes = await asyncio.to_thread(
        _workspace_file_part,
        str(abs_path),
        display_path,
        ref.start_line,
        ref.end_line,
        ctx.total_bytes,
    )
    ctx.parts.append(part)
    ctx.total_bytes += consumed_bytes
