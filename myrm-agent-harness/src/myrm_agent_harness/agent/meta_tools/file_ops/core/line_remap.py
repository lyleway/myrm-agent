"""Line bookkeeping across file versions: where the lines of one content sit in another content.

[INPUT]
- none (imports no other project module)

[OUTPUT]
- LineRange: A 1-indexed, inclusive range of lines
- MATCH_LINE_LIMIT: The size of a changed block up to which its lines are matched one by one
- common_affixes: How many leading and trailing lines two line lists share
- remap_line_ranges: Where line ranges of one content sit in another content

[POS]
Pure line arithmetic for the file activity tracker: a range recorded against one version of a file follows the file
to its next version, whoever made the change.
"""

from __future__ import annotations

from collections.abc import Sequence
from difflib import SequenceMatcher
from enum import StrEnum
from typing import NamedTuple

LineRange = tuple[int, int]

# Matching the lines inside a changed block costs time that grows with the product of its two sides (measured: 3.6 ms
# for 1000 lines of code on each side, 72 ms for 1000 identical lines, 289 ms for 2000), so a larger block is not
# matched and the ranges inside it are given up.
MATCH_LINE_LIMIT = 1000


class _Kind(StrEnum):
    SAME = "same"  # lines both contents hold, at a fixed offset
    CHANGED = "changed"  # lines replaced, removed or inserted
    UNMATCHED = "unmatched"  # a changed block too large to match line by line


class _Block(NamedTuple):
    """A stretch of ``old`` (0-indexed, half-open) and the stretch of ``new`` that took its place."""

    old_start: int
    old_end: int
    new_start: int
    new_end: int
    kind: _Kind


def common_affixes(old_lines: Sequence[str], new_lines: Sequence[str]) -> tuple[int, int]:
    """How many leading and how many trailing lines the two share, no line counted twice."""
    limit = min(len(old_lines), len(new_lines))
    prefix = 0
    while prefix < limit and old_lines[prefix] == new_lines[prefix]:
        prefix += 1
    suffix = 0
    while suffix < limit - prefix and old_lines[-(suffix + 1)] == new_lines[-(suffix + 1)]:
        suffix += 1
    return prefix, suffix


def _blocks(old_lines: Sequence[str], new_lines: Sequence[str]) -> list[_Block]:
    """Cover every line of ``old`` with the block that says what became of it."""
    prefix, suffix = common_affixes(old_lines, new_lines)
    old_end = len(old_lines) - suffix
    new_end = len(new_lines) - suffix
    blocks = [_Block(0, prefix, 0, prefix, _Kind.SAME)]
    old_middle = old_lines[prefix:old_end]
    new_middle = new_lines[prefix:new_end]
    if len(old_middle) > MATCH_LINE_LIMIT or len(new_middle) > MATCH_LINE_LIMIT:
        blocks.append(_Block(prefix, old_end, prefix, new_end, _Kind.UNMATCHED))
    else:
        # autojunk off: it would treat the most frequent lines (blank ones, closing braces) as noise and mismatch them.
        for tag, i1, i2, j1, j2 in SequenceMatcher(None, old_middle, new_middle, autojunk=False).get_opcodes():
            kind = _Kind.SAME if tag == "equal" else _Kind.CHANGED
            blocks.append(_Block(prefix + i1, prefix + i2, prefix + j1, prefix + j2, kind))
    blocks.append(_Block(old_end, len(old_lines), new_end, len(new_lines), _Kind.SAME))
    return blocks


def _place(blocks: Sequence[_Block], index: int, *, first_line: bool) -> int | None:
    """The 0-indexed line of ``new`` that the 0-indexed line ``index`` of ``old`` became.

    A replaced line has no counterpart of its own, so it stands for the lines that replaced it: their first line when
    it opens a range, their last line when it closes one. A range thus covers what replaced the lines it reached into,
    and a range inside removed lines ends before it starts.
    """
    for block in blocks:
        if block.old_start <= index < block.old_end:
            if block.kind is _Kind.SAME:
                return index - block.old_start + block.new_start
            if block.kind is _Kind.UNMATCHED:
                return None
            return block.new_start if first_line else block.new_end - 1
    return None


def remap_line_ranges(old: str, new: str, ranges: Sequence[LineRange]) -> list[LineRange | None]:
    """Where each of ``ranges`` (1-indexed, inclusive lines of ``old``) sits in ``new``; ``None`` when its lines are gone."""
    old_lines = old.split("\n")
    new_lines = new.split("\n")
    blocks = _blocks(old_lines, new_lines)
    moved: list[LineRange | None] = []
    for start, end in ranges:
        first = _place(blocks, start - 1, first_line=True) if 1 <= start <= len(old_lines) else None
        last = _place(blocks, min(end, len(old_lines)) - 1, first_line=False)
        moved.append((first + 1, last + 1) if first is not None and last is not None and first <= last else None)
    return moved
