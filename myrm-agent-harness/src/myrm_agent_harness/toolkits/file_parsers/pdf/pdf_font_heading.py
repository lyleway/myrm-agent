"""Font-based heading detection for PDF files without bookmarks.

Infers the heading hierarchy from font sizes. A sample of the pages fixes the body size and the heading sizes first;
the heading lines of every page are then read from the page the parser is already holding, so each page is laid
out once and only the sampled pages stay in memory ahead of the parse.

[INPUT]
- pdfplumber.page.Page: the pages of the slice being parsed (``chars`` carry text, size and position)

[OUTPUT]
- FontHeadingConfig / DetectedHeading: tuning knobs and one detected heading
- FontHeadingCollector: samples the page slice once, is fed each page before the parser closes it, then returns the
  headings without the titles that repeat on too many pages

[POS]
Font-based heading detection for PDFs without bookmarks. Uses statistical font size analysis with page
header/footer deduplication. Best effort: a failure ends the detection with no headings, never the parse.
"""

from __future__ import annotations

import logging
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, TypedDict, cast

if TYPE_CHECKING:
    from pdfplumber.page import Page

logger = logging.getLogger(__name__)


class _PdfChar(TypedDict):
    """The fields of a pdfplumber character this module reads (pdfplumber types the whole dict as ``dict[str, Any]``)."""

    text: str
    size: float
    top: float
    x0: float


def _page_chars(page: Page) -> list[_PdfChar]:
    return cast("list[_PdfChar]", page.chars)


@dataclass(frozen=True, slots=True)
class FontHeadingConfig:
    """Configuration for font-based heading detection."""

    min_delta: float = 1.5
    max_levels: int = 4
    sample_interval: int = 5
    header_threshold: float = 0.3
    min_title_length: int = 2
    max_title_length: int = 120


@dataclass(frozen=True, slots=True)
class DetectedHeading:
    """A heading detected via font size analysis."""

    level: int
    title: str
    page_num: int


class FontHeadingCollector:
    """Detects headings across the pages of one parse without holding every page in memory.

    Algorithm:
    1. Sample font sizes from every N-th page of the slice to determine the body font size
    2. Identify heading font sizes (larger than body by min_delta)
    3. :meth:`feed` reads the heading lines of each page, in page order, from the page the parser holds
    4. :meth:`headings` filters text appearing on >30% of the pages (page headers/footers)

    The sampled pages are read at construction and stay cached until the parser reaches and closes them; any other
    page is read only when it is fed. A caller that feeds the pages in order and closes each one right after is
    therefore holding the sample plus one page, not the document.
    """

    def __init__(self, pages: Sequence[Page], config: FontHeadingConfig | None = None) -> None:
        self._cfg = config or FontHeadingConfig()
        self._page_count = len(pages)
        self._detected: list[DetectedHeading] = []
        self._failed = False
        self._size_to_level: dict[float, int] = {}
        try:
            self._size_to_level = _compute_heading_sizes(pages, self._cfg)
        except Exception as e:
            self._fail(e)

    def feed(self, page: Page) -> None:
        """Read the heading lines of ``page``; the parser calls it once per page of the slice, before closing the page."""
        if not self._size_to_level or self._failed:
            return
        try:
            self._detected.extend(_page_headings(page, self._size_to_level, self._cfg))
        except Exception as e:
            self._fail(e)

    def headings(self) -> list[DetectedHeading]:
        """The headings of the fed pages in page order; empty when detection found none or failed."""
        if self._failed:
            return []
        result = _deduplicate_headers(self._detected, self._page_count, self._cfg.header_threshold)
        logger.info("Font heading detection: %d headings found across %d pages", len(result), self._page_count)
        return result

    def _fail(self, error: Exception) -> None:
        self._failed = True
        logger.warning("Font heading detection failed: %s", error)


def _compute_heading_sizes(
    pages: Sequence[Page],
    cfg: FontHeadingConfig,
) -> dict[float, int]:
    """Sample font sizes and compute heading size → level mapping."""
    size_counter: Counter[float] = Counter()

    sample_pages = pages[:: cfg.sample_interval]
    for page in sample_pages:
        for char in _page_chars(page):
            if char.get("text", "").strip():
                rounded = round(char["size"] * 2) / 2
                size_counter[rounded] += 1

    if not size_counter:
        return {}

    body_size = size_counter.most_common(1)[0][0]

    heading_sizes = sorted(
        [
            s
            for s, count in size_counter.items()
            if s >= body_size + cfg.min_delta and count < size_counter[body_size] * 0.5
        ],
        reverse=True,
    )

    heading_sizes = heading_sizes[: cfg.max_levels]
    if not heading_sizes:
        logger.debug("Font analysis: body_size=%.1fpt, no heading sizes found", body_size)
        return {}

    size_to_level = {s: i + 1 for i, s in enumerate(heading_sizes)}
    logger.debug(
        "Font analysis: body_size=%.1fpt, heading_sizes=%s",
        body_size,
        heading_sizes,
    )
    return size_to_level


_NOISE_PATTERN = re.compile(r"^[\d\s.·…\-–—]+$")


def _page_headings(
    page: Page,
    size_to_level: dict[float, int],
    cfg: FontHeadingConfig,
) -> list[DetectedHeading]:
    """Heading lines of one page: runs of characters in a heading size, split where the baseline moves."""
    headings: list[DetectedHeading] = []
    page_num = page.page_number
    chars = sorted(_page_chars(page), key=lambda c: (c["top"], c["x0"]))

    current_line_chars: list[_PdfChar] = []
    current_top: float | None = None

    for char in chars:
        rounded_size = round(char["size"] * 2) / 2
        if rounded_size not in size_to_level:
            _flush_line(current_line_chars, page_num, size_to_level, cfg, headings)
            current_line_chars = []
            current_top = None
            continue

        if current_top is not None and abs(char["top"] - current_top) > 2:
            _flush_line(current_line_chars, page_num, size_to_level, cfg, headings)
            current_line_chars = []

        current_line_chars.append(char)
        current_top = char["top"]

    _flush_line(current_line_chars, page_num, size_to_level, cfg, headings)
    return headings


def _flush_line(
    chars: list[_PdfChar],
    page_num: int,
    size_to_level: dict[float, int],
    cfg: FontHeadingConfig,
    output: list[DetectedHeading],
) -> None:
    """Flush accumulated chars as a heading if they meet criteria."""
    if not chars:
        return

    title = "".join(c.get("text", "") for c in chars).strip()

    if len(title) < cfg.min_title_length:
        return
    if len(title) > cfg.max_title_length:
        return
    if title.isdigit():
        return
    if _NOISE_PATTERN.match(title):
        return

    size = round(chars[0]["size"] * 2) / 2
    level = size_to_level.get(size)
    if level is None:
        return

    output.append(DetectedHeading(level=level, title=title, page_num=page_num))


def _deduplicate_headers(
    headings: list[DetectedHeading],
    total_pages: int,
    threshold: float,
) -> list[DetectedHeading]:
    """Remove repeated text appearing on too many pages (likely page headers/footers).

    Only applies when total_pages >= 4 (dedup is meaningless for short documents).
    """
    if total_pages < 4:
        return headings

    title_page_count: Counter[str] = Counter(h.title for h in headings)
    header_titles = {t for t, c in title_page_count.items() if c > total_pages * threshold}

    if header_titles:
        logger.debug(
            "Filtered %d header/footer titles: %s",
            len(header_titles),
            list(header_titles)[:5],
        )

    return [h for h in headings if h.title not in header_titles]
