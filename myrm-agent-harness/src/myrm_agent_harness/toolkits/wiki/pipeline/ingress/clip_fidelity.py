"""Clip fidelity judgement: is a converted page worth keeping in the vault?

[INPUT]
- .types::ClipRejectReason (POS: rejection vocabulary)

[OUTPUT]
- ClipEvaluation: verdict plus the two signals behind it (link-row share, body retention)
- evaluate_clip_markdown: pure verdict for one converted page
- link_row_share, body_retention: the two signals on their own
- PRUNE_MAX_HTML_BYTES: largest HTML the clip path prunes; above it no pruned text exists
- NAVIGATION_RETENTION_CEILING, NAVIGATION_LINK_SHARE_FLOOR: the NAVIGATION_ONLY thresholds (their single home)

[POS]
Pure judgement over Markdown text, no I/O. The vault only ever receives the raw conversion; the pruned text is a
signal and is discarded once judged.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import NamedTuple

from .types import ClipRejectReason

# Pruning cost grows with page size and was only measured up to this size; larger pages are stored without a pruned
# text, so nothing can be said about their navigation share.
PRUNE_MAX_HTML_BYTES = 750_000

# Pruning keeps none of a portal's body rows (0%), while the legitimate link-heavy pages measured (tutorials, function
# manuals, docs home pages) keep at least 27%: the ceiling sits in that gap.
NAVIGATION_RETENTION_CEILING = 0.10
# Portals are 57%-78% link rows; below half a page is not a link directory whatever the pruner did to it.
NAVIGATION_LINK_SHARE_FLOOR = 0.5

# A body row is a prose-sized line; shorter lines are headings, labels and menu fragments.
_BODY_ROW_MIN_CHARS = 60
# The middle of a row survives pruning verbatim far more often than its edges, which carry list markers and links.
_RETENTION_PROBE_CHARS = 30

# One Markdown link and nothing else on the row, optionally behind a list marker.
_LINK_ROW_RE = re.compile(r"(?:[-*+]\s+|\d+[.)]\s+)?\[[^\]]*\]\([^)]*\)")


@dataclass(frozen=True, slots=True)
class ClipEvaluation:
    """Verdict for one converted page and the signals it was drawn from (the signals feed the decision log)."""

    rejected: ClipRejectReason | None
    link_share: float
    retention: float | None


class _RowScan(NamedTuple):
    link_chars: int
    total_chars: int
    body_rows: list[str]


def _scan(markdown: str) -> _RowScan:
    """One pass over the rows: non-whitespace characters in link rows and in total, plus the body rows."""
    link_chars = total_chars = 0
    body_rows: list[str] = []
    for line in markdown.splitlines():
        row = line.strip()
        if not row:
            continue
        size = len("".join(row.split()))
        total_chars += size
        if _LINK_ROW_RE.fullmatch(row):
            link_chars += size
        elif len(row) >= _BODY_ROW_MIN_CHARS:
            body_rows.append(row)
    return _RowScan(link_chars, total_chars, body_rows)


def _probe(row: str) -> str:
    start = len(row) // 2 - _RETENTION_PROBE_CHARS // 2
    return row[start : start + _RETENTION_PROBE_CHARS]


def _retention(body_rows: list[str], fit: str | None) -> float | None:
    if fit is None or not body_rows:
        return None
    return sum(_probe(row) in fit for row in body_rows) / len(body_rows)


def link_row_share(markdown: str) -> float:
    """Share of the non-whitespace characters that sit in link rows (0.0 for a page with no text)."""
    scan = _scan(markdown)
    return scan.link_chars / scan.total_chars if scan.total_chars else 0.0


def body_retention(raw: str, fit: str | None) -> float | None:
    """Share of ``raw``'s body rows whose middle survives in ``fit``; None when it cannot be told.

    ``fit`` is ``None`` when no pruning ran, an empty string when the pruner left nothing (retention 0). It is
    undefined as well when ``raw`` has no body rows.
    """
    return _retention(_scan(raw).body_rows, fit)


def evaluate_clip_markdown(raw: str, fit: str | None) -> ClipEvaluation:
    """Judge a clipped page from its raw Markdown and, when the page was pruned, the pruned Markdown.

    A page with no text is ``EMPTY_BODY``. A page is ``NAVIGATION_ONLY`` when the pruner dropped almost all of its
    body rows *and* it is mostly link rows; either signal alone would also reject legitimate link directories. With
    no pruning (``fit`` is ``None``) retention is undefined and a page is never called navigation-only: reading "not
    pruned" as "pruned to nothing" would reject exactly those directories.
    """
    scan = _scan(raw)
    if scan.total_chars == 0:
        return ClipEvaluation(ClipRejectReason.EMPTY_BODY, 0.0, None)

    link_share = scan.link_chars / scan.total_chars
    retention = _retention(scan.body_rows, fit)
    navigation_only = (
        retention is not None and retention < NAVIGATION_RETENTION_CEILING and link_share >= NAVIGATION_LINK_SHARE_FLOOR
    )
    return ClipEvaluation(ClipRejectReason.NAVIGATION_ONLY if navigation_only else None, link_share, retention)
