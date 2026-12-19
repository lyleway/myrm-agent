"""Batch string-replace application for file edits.

[INPUT]
- utils.fuzzy_match::fuzzy_replace, CONTENT_PRESERVING_MIN_CONFIDENCE (POS: Progressive fuzzy match chain and the floor that keeps edits from rewriting lines the caller did not name)
- utils.closest_lines::find_closest_lines (POS: "Did you mean?" hint for a text that was not found)
- core.operation_context::StrReplaceEdit (POS: Single edit payload)
- utils.line_endings::detect_line_ending, normalize_line_endings (POS: Line-ending rules shared by the edit pipeline and the view)

[OUTPUT]
- apply_batch_str_replace: In-memory sequential batch apply
- validate_edits_batch, check_non_overlapping_edits, compute_batch_edit_line_range
- EditMatchError, EditFailureKind: an edit whose old_str cannot be applied (not found, matches more than once,
  overlaps another edit), with the kind the tool maps to a hint

[POS]
Batch str-replace engine. Applies up to MAX_EDITS edits in one in-memory pass before a single disk write.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from typing import Literal

from myrm_agent_harness.utils.closest_lines import find_closest_lines
from myrm_agent_harness.utils.fuzzy_match import CONTENT_PRESERVING_MIN_CONFIDENCE, fuzzy_replace

from .operation_context import StrReplaceEdit

logger = logging.getLogger(__name__)

MAX_EDITS_PER_CALL = 20

type EditFailureKind = Literal["not_found", "ambiguous", "overlap"]


class EditMatchError(ValueError):
    """An edit whose ``old_str`` cannot be applied to the file as it stands; ``kind`` says why.

    The tool picks the hint it gives the model from ``kind``, so the wording of the message can change without
    taking the hint with it.
    """

    def __init__(self, kind: EditFailureKind, message: str) -> None:
        super().__init__(message)
        self.kind = kind


def validate_edits_batch(edits: Sequence[StrReplaceEdit]) -> None:
    """Validate edit count and non-empty old_str entries."""
    if not edits:
        raise ValueError("STR_REPLACE operation requires non-empty 'edits'")
    if len(edits) > MAX_EDITS_PER_CALL:
        raise ValueError(f"At most {MAX_EDITS_PER_CALL} edits per call (got {len(edits)})")
    for index, edit in enumerate(edits, start=1):
        if not edit.old_str:
            raise ValueError(f"Edit {index}: old_str cannot be empty")


def _find_exclusive_span(content: str, old_str: str) -> tuple[int, int] | None:
    idx = content.find(old_str)
    if idx < 0:
        return None
    count = content.count(old_str)
    if count > 1:
        raise EditMatchError(
            "ambiguous", f"Found {count} matches. Please provide more context to make the match unique."
        )
    return idx, idx + len(old_str)


def check_non_overlapping_edits(content: str, edits: Sequence[StrReplaceEdit]) -> None:
    """Reject edits whose exact-match spans overlap in the original file."""
    ranges: list[tuple[int, int]] = []
    for i, edit in enumerate(edits):
        span = _find_exclusive_span(content, edit.old_str)
        if span is None:
            continue
        start, end = span
        for j, (prev_start, prev_end) in enumerate(ranges):
            if not (end <= prev_start or start >= prev_end):
                raise EditMatchError(
                    "overlap",
                    f"Edits {j + 1} and {i + 1} overlap in the original file; "
                    "merge into one edit or reorder so regions are disjoint.",
                )
        ranges.append((start, end))


def _as_lf(content: str, edits: Sequence[StrReplaceEdit]) -> tuple[str, Sequence[StrReplaceEdit]]:
    """``content`` and the text of ``edits`` with LF line endings, the form every match runs on.

    A model writes its edits with ``\\n`` whatever the file uses, and the fuzzy strategies join the lines they match
    with ``\\n``: on CRLF text a multi-line ``old_str`` has no exact match, and a fuzzy one is a text the content
    does not hold.
    """
    from ..utils.line_endings import normalize_line_endings

    lf_content = normalize_line_endings(content, "\n") if "\r" in content else content
    lf_edits = tuple(
        StrReplaceEdit(
            old_str=normalize_line_endings(edit.old_str, "\n"),
            new_str=normalize_line_endings(edit.new_str, "\n"),
        )
        for edit in edits
    )
    return lf_content, lf_edits


def _compute_edit_line_range(content: str, old_str: str) -> tuple[int, int]:
    """Compute the 1-indexed line range affected by a str_replace operation."""
    idx = content.find(old_str)
    if idx < 0:
        total = content.count("\n") + 1
        return 1, total

    start_line = content[:idx].count("\n") + 1
    end_line = start_line + old_str.count("\n")
    return start_line, end_line


def compute_batch_edit_line_range(content: str, edits: Sequence[StrReplaceEdit]) -> tuple[int, int]:
    """Union of 1-indexed line ranges affected by all edits on original content: the window auto-verify keeps diagnostics in."""
    from ..utils.line_endings import detect_line_ending

    if not edits:
        total = content.count("\n") + 1
        return 1, total
    if detect_line_ending(content):
        content, edits = _as_lf(content, edits)
    starts: list[int] = []
    ends: list[int] = []
    for edit in edits:
        start, end = _compute_edit_line_range(content, edit.old_str)
        starts.append(start)
        ends.append(end)
    return min(starts), max(ends)


def apply_batch_str_replace(content: str, edits: Sequence[StrReplaceEdit]) -> tuple[str, list[str]]:
    """Apply edits sequentially in memory. Returns (new_content, strategies_used).

    Matching runs on LF text and the file's own line endings are written back, so a CRLF file stays CRLF.
    """
    from ..utils.line_endings import detect_line_ending, normalize_line_endings

    validate_edits_batch(edits)
    original_eol = detect_line_ending(content)
    if original_eol:
        content, edits = _as_lf(content, edits)
    check_non_overlapping_edits(content, edits)

    current = content
    strategies: list[str] = []

    for index, edit in enumerate(edits, start=1):
        if edit.old_str in current:
            count = current.count(edit.old_str)
            if count > 1:
                raise EditMatchError(
                    "ambiguous",
                    f"Edit {index}: found {count} matches. Please provide more context to make the match unique.",
                )
            current = current.replace(edit.old_str, edit.new_str, 1)
            strategies.append("exact")
            continue

        result = fuzzy_replace(
            current,
            edit.old_str,
            edit.new_str,
            min_confidence=CONTENT_PRESERVING_MIN_CONFIDENCE,
        )
        if result.success:
            logger.info(
                "Fuzzy match succeeded: strategy=%s confidence=%.2f edit_index=%d",
                result.strategy,
                result.confidence,
                index,
            )
            current = result.content
            strategies.append(result.strategy)
            continue

        err_msg = f"Edit {index}: text not found in file.\nSearched for:\n{edit.old_str}"
        hint = find_closest_lines(edit.old_str, current)
        if hint:
            err_msg += hint
        raise EditMatchError("not_found", err_msg)

    if original_eol:
        current = normalize_line_endings(current, original_eol)
    return current, strategies


__all__ = [
    "MAX_EDITS_PER_CALL",
    "EditFailureKind",
    "EditMatchError",
    "apply_batch_str_replace",
    "check_non_overlapping_edits",
    "compute_batch_edit_line_range",
    "validate_edits_batch",
]
