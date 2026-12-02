"""The names a path text is read for: the literal segments of the protected-file patterns.

A protected file is found by a match pattern whose every segment is a literal name or ``**``, so a text can be one only
if it holds one of those names as a whole segment. The candidate rule and the fold both rely on that: the candidate
rule keeps a text that holds such a name, and the fold keeps such a segment where it stands.

[INPUT]
- agent.security.path_security::PROTECTED_INSTRUCTION_PATTERNS, EXECUTABLE_GIT_METADATA_PATTERNS (POS: the match patterns of the files a script may not write)

[OUTPUT]
- PROTECTED_LITERAL_SEGMENTS: every glob-free segment of those patterns
- PROTECTED_LITERAL_SEGMENT: the compiled search for a segment spelled as one of them, in any case
- has_protected_literal(text) -> bool: whether a text holds such a segment

[POS]
The one place the floor learns which names matter; derived from the patterns, never copied from them.
"""

from __future__ import annotations

import re

from myrm_agent_harness.agent.security.path_security import (
    EXECUTABLE_GIT_METADATA_PATTERNS,
    PROTECTED_INSTRUCTION_PATTERNS,
)

__all__ = ("PROTECTED_LITERAL_SEGMENT", "PROTECTED_LITERAL_SEGMENTS", "has_protected_literal")

_GLOB_CHARACTERS = frozenset("*?[]{}")


def _literal_segments() -> tuple[str, ...]:
    names: dict[str, None] = {}
    for pattern in (*PROTECTED_INSTRUCTION_PATTERNS, *EXECUTABLE_GIT_METADATA_PATTERNS):
        for segment in re.split(r"[/\\]", pattern):
            if segment and not _GLOB_CHARACTERS.intersection(segment):
                names[segment] = None
    return tuple(names)


PROTECTED_LITERAL_SEGMENTS: tuple[str, ...] = _literal_segments()

# Matching ignores case like the patterns do, and a backslash separates like a slash because the match reads both.
PROTECTED_LITERAL_SEGMENT = re.compile(
    r"(?<![^/\\])(?:" + "|".join(re.escape(name) for name in PROTECTED_LITERAL_SEGMENTS) + r")(?![^/\\])",
    re.IGNORECASE,
)


def has_protected_literal(text: str) -> bool:
    """Whether *text* holds a segment spelled as a protected name."""
    return PROTECTED_LITERAL_SEGMENT.search(text) is not None
