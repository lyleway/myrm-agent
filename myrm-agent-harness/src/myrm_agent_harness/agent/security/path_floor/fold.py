"""Reading a deep path in a bounded number of segments: the lexical reading and the fold.

A path with thousands of segments cannot be handed to the path policy whole: resolving costs time in proportion to its
segments, and typed text past a limit is refused before it is resolved. Almost all of such a path is filler, so the
fold keeps what a verdict can depend on and stands a placeholder for each run it drops: the first ``head`` segments
(a forbidden zone is a prefix, so the head reaches as deep as the deepest zone), every segment spelled as a protected
name (a protected file is found by its names, so each stays where it stands, next to its neighbours), and the last
segments (the file itself). The paths here are clean: single slashes, no ``.`` or empty segment, which is what
``normpath`` and ``realpath`` return.

[INPUT]
- .literals::PROTECTED_LITERAL_SEGMENT (POS: the search for a segment spelled as a protected name)
- agent.security.checks::zone_real_path (POS: the absolute path a configured zone is compared as)
- agent.security.path_security::MAX_PATH_SEGMENTS (POS: the most segments typed path text may name)

[OUTPUT]
- count_segments(path) -> int: segments of a clean path
- lexical_reading(spelled) -> str: the path a spelling names with every separator and dot read, no link followed
- fold_head(policy) -> int: how many leading segments a fold keeps for a policy
- needs_fold(path) -> bool: whether a path is too long or too deep to be checked whole
- fold_path(path, head) -> str | None: the folded path, or None when even that names too many segments

[POS]
Bounded readings for the MCP path floor; everything is block-wise string work, so a 10 MiB text is never split into a list.
"""

from __future__ import annotations

import os
import re

from myrm_agent_harness.agent.security.checks import zone_real_path
from myrm_agent_harness.agent.security.path_floor.literals import PROTECTED_LITERAL_SEGMENT
from myrm_agent_harness.agent.security.path_security import (
    MAX_PATH_LENGTH,
    MAX_PATH_SEGMENTS,
    exceeds_path_segment_limit,
)
from myrm_agent_harness.agent.security.types import PathPolicy

__all__ = ("count_segments", "fold_head", "fold_path", "lexical_reading", "needs_fold")

# A fold keeps at least this many leading segments, whatever the zones are: no real path is deeper than half the limit.
HEAD_FLOOR = 24
# The segments a fold keeps at the end: the file and the directories around it.
TAIL_SEGMENTS = 16
# The most leading ``..`` a relative reading keeps; further ones name nothing more.
MAX_LEADING_PARENTS = 40

_LEADING_PARENTS = re.compile(r"(?:\.\.(?:/|$))+")


def _slash_run(path: str) -> tuple[int, int]:
    """The offsets of the first and the one past the last character of *path* outside its leading and trailing slashes."""
    start = 0
    end = len(path)
    while start < end and path[start] == "/":
        start += 1
    while end > start and path[end - 1] == "/":
        end -= 1
    return start, end


def count_segments(path: str) -> int:
    """The number of segments in a clean path (``/a/b`` has 2, ``/`` and ``""`` have 0), counted without a split."""
    start, end = _slash_run(path)
    return 0 if end == start else path.count("/", start, end) + 1


def lexical_reading(spelled: str) -> str:
    """The path a spelling names when every ``\\`` is a ``/`` and every ``.`` and ``..`` segment is applied, no link followed.

    Leading ``..`` of a relative reading are clamped, so the text stays bounded however many were typed.
    """
    reading = os.path.normpath(spelled.replace("\\", "/"))
    parents = _LEADING_PARENTS.match(reading)
    if parents is None or parents.group().count("..") <= MAX_LEADING_PARENTS:
        return reading
    clamped = [".."] * MAX_LEADING_PARENTS
    if rest := reading[parents.end() :]:
        clamped.append(rest)
    return "/".join(clamped)


def fold_head(policy: PathPolicy) -> int:
    """How many leading segments a fold keeps for *policy*: the depth of its deepest forbidden zone, at least ``HEAD_FLOOR``.

    A zone is compared as ``zone_real_path`` resolves it, so its depth is counted the same way: a zone that is a link
    to a deep directory is as deep as the directory.
    """
    deepest = max((count_segments(zone_real_path(zone)) for zone in policy.forbidden_paths), default=0)
    return max(HEAD_FLOOR, deepest)


def needs_fold(path: str) -> bool:
    """Whether *path* is too long or too deep to be handed to the path policy whole."""
    return len(path) > MAX_PATH_LENGTH or exceeds_path_segment_limit(path)


def fold_path(path: str, head: int) -> str | None:
    """*path* reduced to its first *head* segments, every protected name and its last segments, a ``_`` for each run dropped.

    ``None`` when the fold still names more segments than ``MAX_PATH_SEGMENTS``: a path that needs more than that to
    be judged is refused instead of judged on less.
    """
    lead, end = _slash_run(path)
    segments = path.count("/", lead, end) + 1 if end > lead else 0
    if segments <= head + TAIL_SEGMENTS:
        return path if segments <= MAX_PATH_SEGMENTS else None

    head_close = lead - 1
    for _ in range(head):
        head_close = path.find("/", head_close + 1, end)
    tail_open = end
    for _ in range(TAIL_SEGMENTS):
        tail_open = path.rfind("/", lead, tail_open)

    pieces = [path[lead:head_close]]
    kept = head + TAIL_SEGMENTS
    cursor = head_close + 1
    for name in PROTECTED_LITERAL_SEGMENT.finditer(path, cursor, tail_open):
        start, stop = name.span()
        added = 2 if start > cursor else 1
        if kept + added > MAX_PATH_SEGMENTS:
            return None
        kept += added
        if start > cursor:
            pieces.append("_")
        pieces.append(name.group())
        cursor = stop + 1
    if cursor < tail_open:
        if kept + 1 > MAX_PATH_SEGMENTS:
            return None
        pieces.append("_")
    pieces.append(path[tail_open + 1 : end])
    return path[:lead] + "/".join(pieces)
