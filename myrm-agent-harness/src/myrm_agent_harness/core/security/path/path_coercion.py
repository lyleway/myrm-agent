"""Runtime path coercion and content disambiguation.

Decides whether a runtime value is a filesystem path at all: text content (multiline, fenced or oversized) and
``unittest.mock`` objects (which implement ``os.PathLike``) are not. Every path check that can be handed arbitrary
text runs behind this guard. It also bounds how many segments typed path text may name, the CPU guard in front of
every path resolution. It lives apart from the checks so that ``filesystem`` and ``rules`` share it without
either importing the other.

[INPUT]
- (none — stdlib only: os, pathlib, re, itertools)

[OUTPUT]
- MAX_PATH_LENGTH: int — longest text read as a path (4096 characters)
- MAX_PATH_SEGMENTS: int — most segments typed path text may name before it is refused unresolved (64)
- is_oversized_path(value) -> bool — whether a string is longer than MAX_PATH_LENGTH, the only shape a path predicate refuses by itself
- is_content_not_path(value) -> bool — whether a string is multiline, fenced or oversized text content rather than a path
- exceeds_path_segment_limit(value) -> bool — whether typed path text names more than MAX_PATH_SEGMENTS segments
- coerce_filesystem_path(value) -> Path | None — runtime path coercion; rejects blank text, unittest.mock objects and text content

[POS]
Path coercion and content disambiguation — the type guard in front of every path check.
"""

from __future__ import annotations

import os
import re
from itertools import islice
from pathlib import Path

__all__ = (
    "MAX_PATH_LENGTH",
    "MAX_PATH_SEGMENTS",
    "coerce_filesystem_path",
    "exceeds_path_segment_limit",
    "is_content_not_path",
    "is_oversized_path",
)

MAX_PATH_LENGTH: int = 4096

# 2x the deepest real path measured under seven roots (363,716 directories: 32 segments, 33 for a file; p99.9 is 31).
MAX_PATH_SEGMENTS: int = 64

_SEGMENT = re.compile(r"[^/\\]+")


def is_oversized_path(value: object) -> bool:
    """Return True if *value* is text longer than ``MAX_PATH_LENGTH``: no path the host can open is that long.

    The only shape a protection predicate refuses by itself. A line break or a code fence is no reason to treat a
    name as no path: POSIX allows both in a directory name, so a predicate that answered ``False`` for them would
    let ``.git/config`` or ``AGENTS.md`` below such a directory go unprotected.
    """
    return isinstance(value, str) and len(value) > MAX_PATH_LENGTH


def is_content_not_path(value: object) -> bool:
    """Return True if *value* is clearly multiline/oversized text content rather than a path.

    Defends against bugs where memory plugins or URI guards misclassify code snippets,
    Markdown text, or multiline strings as filesystem paths, preventing OS Errno 36
    (File name too long) and false-positive security alerts. It decides what text a boundary accepts as a
    path; the protection predicates ask ``is_oversized_path`` instead and judge every other text by its names.
    """
    if not isinstance(value, str):
        return False
    if is_oversized_path(value):
        return True
    if "\n" in value or "\r" in value:
        return True
    return "```" in value


def exceeds_path_segment_limit(value: str) -> bool:
    """Return True if the text *value* names more than ``MAX_PATH_SEGMENTS`` segments (``/`` and ``\\`` both separate).

    A CPU guard on typed text, not a verdict on where it points: resolving a path costs time in proportion to its
    segments, and ``'a/' * N`` typed into a path argument has no real path behind it. The scan stops at the first
    segment past the limit, so the check costs the same however long the text is.
    """
    return sum(1 for _ in islice(_SEGMENT.finditer(value), MAX_PATH_SEGMENTS + 1)) > MAX_PATH_SEGMENTS


def _is_unittest_mock(value: object) -> bool:
    """True when *value* is a unittest.mock object (implements os.PathLike via __fspath__)."""
    return getattr(type(value), "__module__", "") == "unittest.mock"


def coerce_filesystem_path(value: object) -> Path | None:
    """Coerce a runtime value to a filesystem path, or return None if invalid.

    Only ``str``, ``Path``, and non-mock ``os.PathLike`` are accepted. Rejects
    MagicMock, blank text, multiline text, oversized content, and other non-path objects.
    """
    if value is None:
        return None
    if _is_unittest_mock(value):
        return None
    if isinstance(value, Path):
        return value
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped or is_content_not_path(stripped):
            return None
        return Path(stripped)
    if isinstance(value, os.PathLike):
        return Path(value)
    return None
