"""Bounded regex replacement, the ReDoS guard of every redaction pass.

A regex that backtracks on adversarial text takes time that grows with the text, so a long text is cut into
overlapping chunks and each chunk is matched on its own.

[INPUT]
- (none) — standard library only

[OUTPUT]
- ``_replace_pattern_bounded(text, pattern, replacer)`` — ``pattern.sub`` that stays linear on a long text

[POS]
Leaf helper of the redaction domain; ``engine.py``, ``command_line.py``, ``header_patterns.py`` and
``command_patterns.py`` apply their patterns through it.
"""

from __future__ import annotations

import re
from collections.abc import Callable

# ── Bounded replace constants (ReDoS guard) ──────────────────────────
_REDACT_REGEX_CHUNK_THRESHOLD = 32768  # 32KB
_REDACT_REGEX_CHUNK_SIZE = 16384  # 16KB
_CHUNK_OVERLAP = 4096  # a match of up to this many characters lies whole in one window


def _replace_pattern_bounded(
    text: str,
    pattern: re.Pattern[str],
    replacer: str | Callable[[re.Match[str]], str],
    chunk_threshold: int = _REDACT_REGEX_CHUNK_THRESHOLD,
    chunk_size: int = _REDACT_REGEX_CHUNK_SIZE,
) -> str:
    """Replace pattern with bounded chunking to prevent ReDoS.

    Each chunk and the ``_CHUNK_OVERLAP`` characters after it form the window a match is found in: a match of at
    most ``_CHUNK_OVERLAP`` characters lies whole in one window; a longer one that ends past its window is cut at
    the window's end, so the pattern finds only the part inside it, or nothing when it needs its ending, and the
    rest of the value stays.  A match that two windows both see is applied once, the longer one winning, since the
    earlier window may see it cut.  Results are assembled with a single forward join (O(n)).

    Args:
        text: Input text
        pattern: Compiled regex pattern
        replacer: Replacement string or callable
        chunk_threshold: Min text length to trigger chunking (default: 32KB)
        chunk_size: Size of each chunk (default: 16KB)

    Returns:
        Redacted text
    """
    if len(text) <= chunk_threshold:
        return pattern.sub(replacer, text)

    matches: list[tuple[int, int, str]] = []
    index_by_start: dict[int, int] = {}

    pos = 0
    while pos < len(text):
        chunk_end = min(pos + chunk_size + _CHUNK_OVERLAP, len(text))
        chunk = text[pos:chunk_end]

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

        pos += chunk_size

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
