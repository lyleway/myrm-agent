"""Runtime path coercion and content disambiguation.

Decides whether a runtime value is a filesystem path at all: text content (multiline, fenced or oversized) and
``unittest.mock`` objects (which implement ``os.PathLike``) are not. Every path check that can be handed arbitrary
text runs behind this guard. It lives apart from the checks so that ``filesystem`` and ``rules`` share it without
either importing the other.

[INPUT]
- (none — stdlib only: os, pathlib)

[OUTPUT]
- MAX_PATH_LENGTH: int — longest text read as a path (4096 characters)
- is_content_not_path(value) -> bool — whether a string is multiline, fenced or oversized text content rather than a path
- coerce_filesystem_path(value) -> Path | None — runtime path coercion; rejects blank text, unittest.mock objects and text content

[POS]
Path coercion and content disambiguation — the type guard in front of every path check.
"""

from __future__ import annotations

import os
from pathlib import Path

__all__ = (
    "MAX_PATH_LENGTH",
    "coerce_filesystem_path",
    "is_content_not_path",
)

MAX_PATH_LENGTH: int = 4096


def is_content_not_path(value: object) -> bool:
    """Return True if *value* is clearly multiline/oversized text content rather than a path.

    Defends against bugs where memory plugins or URI guards misclassify code snippets,
    Markdown text, or multiline strings as filesystem paths, preventing OS Errno 36
    (File name too long) and false-positive security alerts.
    """
    if not isinstance(value, str):
        return False
    if len(value) > MAX_PATH_LENGTH:
        return True
    if "\n" in value or "\r" in value:
        return True
    return "```" in value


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
