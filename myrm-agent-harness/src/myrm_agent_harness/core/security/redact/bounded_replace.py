"""Bounded regex replacement, the ReDoS guard of every redaction pass.

A regex that backtracks on adversarial text takes time that grows with the text, so a long text is cut into
overlapping chunks and each chunk is matched on its own.  A chunk and the window it is matched in end where a line ends,
or at a separator, so a value written on one line is whole in a window unless the line runs on for more than
``_CUT_REACH`` characters past the cut.

[INPUT]
- (none) — standard library only

[OUTPUT]
- ``_replace_pattern_bounded(text, pattern, replacer)`` — ``pattern.sub`` that stays linear on a long text

[POS]
Bounded regex replacement, the ReDoS guard of every redaction pass; a leaf helper of the redaction domain that
``engine.py``, ``command_line.py``, ``header_patterns.py`` and ``command_patterns.py`` apply their patterns through.
"""

from __future__ import annotations

import re
from collections.abc import Callable

# ── Bounded replace constants (ReDoS guard) ──────────────────────────
_REDACT_REGEX_CHUNK_THRESHOLD = 32768  # 32KB
_REDACT_REGEX_CHUNK_SIZE = 16384  # 16KB
_CHUNK_OVERLAP = 4096  # a match of up to this many characters lies whole in one window
_CUT_REACH = 16384  # how far past its nominal end a chunk or a window may reach for a line end or a separator
# Where a cut with no line end in reach falls: before the next of these, so minified JSON or a space-separated log
# line is cut between two values and not inside one.
_SEPARATOR_RE = re.compile(r"[\s,;]")


def _clean_cut(text: str, nominal: int) -> int:
    """The end of a chunk or of a window whose size ends at ``nominal``, reaching on to a clean cut.

    The cut is the end of the line that holds the character before ``nominal``, so a value on one line is whole and a
    ``^`` anchor sees only real line starts; a text with no line end within ``_CUT_REACH`` characters is cut before
    the next whitespace, comma or semicolon; with none of those in reach the cut stays at ``nominal``.
    """
    if nominal >= len(text):
        return len(text)
    limit = nominal + _CUT_REACH
    newline = text.find("\n", nominal - 1, limit)
    if newline != -1:
        return newline + 1
    separator = _SEPARATOR_RE.search(text, nominal, limit)
    return separator.start() if separator is not None else nominal


def _replace_pattern_bounded(
    text: str,
    pattern: re.Pattern[str],
    replacer: str | Callable[[re.Match[str]], str],
    chunk_threshold: int = _REDACT_REGEX_CHUNK_THRESHOLD,
    chunk_size: int = _REDACT_REGEX_CHUNK_SIZE,
) -> str:
    """Replace pattern with bounded chunking to prevent ReDoS.

    Each chunk and the ``_CHUNK_OVERLAP`` characters after it form the window a match is found in; the chunk ends and
    the window ends at a clean cut (``_clean_cut``).  A match of at most ``_CHUNK_OVERLAP`` characters lies whole in
    one window wherever it starts, and so does a longer one that starts in the chunk and ends before the cut that
    follows the window's size, as a value on one line or between two separators does; any other match that ends past
    its window is cut at the window's end, so the pattern finds only the part inside it, or nothing when it needs its
    ending, and the rest of the value stays.  A match that two windows both see is applied once, the longer one
    winning, since the earlier window may see it cut.  Results are assembled with a single forward join (O(n)).

    Args:
        text: Input text
        pattern: Compiled regex pattern
        replacer: Replacement string or callable
        chunk_threshold: Min text length to trigger chunking (default: 32KB)
        chunk_size: Size of each chunk before it reaches on to a clean cut (default: 16KB)

    Returns:
        Redacted text
    """
    if len(text) <= chunk_threshold:
        return pattern.sub(replacer, text)

    matches: list[tuple[int, int, str]] = []
    index_by_start: dict[int, int] = {}

    pos = 0
    while pos < len(text):
        chunk_end = _clean_cut(text, pos + chunk_size)
        chunk = text[pos : _clean_cut(text, chunk_end + _CHUNK_OVERLAP)]

        for m in pattern.finditer(chunk):
            abs_start = pos + m.start()
            abs_end = pos + m.end()
            seen = index_by_start.get(abs_start)
            if seen is not None and abs_end <= matches[seen][1]:
                continue
            repl = replacer(m) if callable(replacer) else m.expand(replacer)
            if seen is None:
                index_by_start[abs_start] = len(matches)
                matches.append((abs_start, abs_end, repl))
            else:
                matches[seen] = (abs_start, abs_end, repl)

        pos = chunk_end

    if not matches:
        return text

    parts: list[str] = []
    last_end = 0
    for abs_start, abs_end, repl in matches:
        # 分块重叠区可能产出区间重叠的 match（如 IGNORECASE 下 `[A-Z_]` 前缀贪婪
        # 吃掉 `KEY` 前 50 个连续字母产生长 key match，与后续短 key match 区间重叠）。
        # 重叠 match 若一并拼接会把文本重复插入，须跳过（index_by_start 只防同 start）。
        if abs_start < last_end:
            continue
        parts.append(text[last_end:abs_start])
        parts.append(repl)
        last_end = abs_end
    parts.append(text[last_end:])
    return "".join(parts)
