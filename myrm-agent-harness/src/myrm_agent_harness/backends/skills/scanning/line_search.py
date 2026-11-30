"""Windowed regex search over one line, the ReDoS bound of the skill scanner.

A scanner pattern with an open-ended ``.*`` or a repeated group takes time proportional to the square of the line it
reads (131,072 characters of ``send x print `` take the worst of them 42 s), and a skill file of up to 512 KB may be a
single line. A long line is therefore read window by window, so the time is linear in the line.

[INPUT]
- re (POS: standard library regular expressions)

[OUTPUT]
- LINE_WINDOW: the most characters a pattern reads at once
- WINDOW_OVERLAP: the characters two neighbouring windows share
- line_matches(pattern, line): whether the pattern matches anywhere in the line

[POS]
Leaf helper of the skill scanner; ``scanner.py`` reads every line through it. A match no longer than
``WINDOW_OVERLAP`` characters lies whole inside at least one window, so it is found wherever it sits in a long line,
exactly as in a short one; a match wider than a window (an open-ended ``.*`` bridging unrelated text) is not. The end of
a window counts as the end of the text for ``$`` and ``\\b``, so a match that touches a cut can be seen cut; the next
window sees the same text whole.
"""

from __future__ import annotations

import re

LINE_WINDOW = 1024
# Wider than the widest bounded scanner pattern (231 characters); ``test_line_search.py`` holds every bounded pattern to it.
WINDOW_OVERLAP = 256

_STRIDE = LINE_WINDOW - WINDOW_OVERLAP


def line_matches(pattern: re.Pattern[str], line: str) -> bool:
    """Whether ``pattern`` matches anywhere in ``line``, reading at most ``LINE_WINDOW`` characters at a time."""
    if len(line) <= LINE_WINDOW:
        return pattern.search(line) is not None
    # ``pos``/``endpos`` read the line in place (no slice copies) and keep ``^`` and look-behinds true to the line.
    return any(
        pattern.search(line, start, start + LINE_WINDOW) is not None
        for start in range(0, len(line) - WINDOW_OVERLAP, _STRIDE)
    )
