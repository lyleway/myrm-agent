"""The font heading collector reads each page once, inside the parse, and agrees with the two-pass detector it replaced.

The replaced detector (sample, then read every page up front, then deduplicate) stays here as the oracle: the
collector must return the same headings for the same pages, while holding only the sampled pages ahead of the parse.
"""

import asyncio
import random
import threading
import time
from collections import Counter
from typing import cast
from unittest.mock import patch

import pytest
from pdfplumber.page import Page

from myrm_agent_harness.toolkits.file_parsers.base import PDFParseResult
from myrm_agent_harness.toolkits.file_parsers.pdf.pdf import PDFParseCancelledError, PDFPlumberParser
from myrm_agent_harness.toolkits.file_parsers.pdf.pdf_content_extractor import extract_pdf_content
from myrm_agent_harness.toolkits.file_parsers.pdf.pdf_font_heading import (
    _NOISE_PATTERN,
    DetectedHeading,
    FontHeadingCollector,
    FontHeadingConfig,
    _compute_heading_sizes,
    _deduplicate_headers,
    _flush_line,
    _PdfChar,
)


def _old_extract(pages: list, size_to_level: dict[float, int], cfg: FontHeadingConfig) -> list[DetectedHeading]:
    """The previous detector's reading step, over every page of the document."""
    headings: list[DetectedHeading] = []
    for page in pages:
        chars = sorted(page.chars, key=lambda c: (c["top"], c["x0"]))
        line: list[_PdfChar] = []
        top: float | None = None
        for char in chars:
            if round(char["size"] * 2) / 2 not in size_to_level:
                _flush_line(line, page.page_number, size_to_level, cfg, headings)
                line, top = [], None
                continue
            if top is not None and abs(char["top"] - top) > 2:
                _flush_line(line, page.page_number, size_to_level, cfg, headings)
                line = []
            line.append(char)
            top = char["top"]
        _flush_line(line, page.page_number, size_to_level, cfg, headings)
    return headings


def _old_detect(pages: list, cfg: FontHeadingConfig) -> list[DetectedHeading]:
    """The previous detector: sample, read every page, then drop the titles that repeat on too many pages."""
    size_to_level = _compute_heading_sizes(pages, cfg)
    if not size_to_level:
        return []
    return _deduplicate_headers(_old_extract(pages, size_to_level, cfg), len(pages), cfg.header_threshold)


class _Tracker:
    """Which pages hold their layout right now: a page is loaded on first read and freed by ``close``."""

    def __init__(self) -> None:
        self.loaded: set[int] = set()
        self.loads: Counter[int] = Counter()
        self.max_loaded = 0

    def load(self, number: int) -> None:
        if number not in self.loaded:
            self.loaded.add(number)
            self.loads[number] += 1
            self.max_loaded = max(self.max_loaded, len(self.loaded))

    def unload(self, number: int) -> None:
        self.loaded.discard(number)


class _Page:
    """A page that counts layouts the way pdfplumber does: reading ``chars`` or the text loads it, ``close`` frees it."""

    def __init__(
        self, number: int, chars: list[_PdfChar], tracker: _Tracker, on_text: threading.Event | None = None
    ) -> None:
        self.page_number = number
        self._chars = chars
        self._tracker = tracker
        self._on_text = on_text

    @property
    def chars(self) -> list[_PdfChar]:
        self._tracker.load(self.page_number)
        return self._chars

    def extract_text(self, **_: float) -> str:
        self._tracker.load(self.page_number)
        if self._on_text is not None:
            self._on_text.set()
        return f"page {self.page_number}"

    def close(self) -> None:
        self._tracker.unload(self.page_number)


def _char(text: str, size: float, top: float, x0: float = 0.0) -> _PdfChar:
    return {"text": text, "size": size, "top": top, "x0": x0}


def _line(title: str, size: float, top: float) -> list[_PdfChar]:
    return [_char(c, size, top, i * 5.0) for i, c in enumerate(title)]


def _doc(count: int, tracker: _Tracker, *, heading_pages: int | None = None) -> list[_Page]:
    """``count`` pages: ten-point body, a distinct 14-point heading on each of the first ``heading_pages`` pages."""
    pages = []
    for number in range(1, count + 1):
        chars = [_char("x", 10.0, 100.0 + i, i) for i in range(120)]
        if heading_pages is None or number <= heading_pages:
            chars += _line(f"Section {number}", 14.0, 10.0)
        pages.append(_Page(number, chars, tracker))
    return pages


_TITLES = [
    "Introduction",
    "Methods",
    "Related Work",
    "12",
    "...",
    "A",
    "x" * 130,
    "第一章 总则",
    "1.2.3",
    "Results and Discussion",
]


def _random_page(rng: random.Random, number: int) -> list[_PdfChar]:
    chars = [_char("x", 10.0, 200.0 + i * 0.5, i) for i in range(rng.randint(60, 140))]
    if rng.random() < 0.9:
        chars += _line("Annual Report", 14.0, 5.0)  # a running header: repeats on most pages
    top = 20.0
    for _ in range(rng.randint(0, 4)):
        top += rng.choice([1.0, 8.0, 30.0])
        chars += _line(rng.choice(_TITLES), rng.choice([18.0, 14.0, 12.0, 11.5]), top)
    rng.shuffle(chars)
    return chars


def _detect(pages: list, cfg: FontHeadingConfig) -> list[DetectedHeading]:
    collector = FontHeadingCollector(pages, cfg)
    for page in pages:
        collector.feed(page)
    return collector.headings()


@pytest.mark.parametrize("seed", range(60))
def test_collector_matches_the_two_pass_detector(seed: int) -> None:
    rng = random.Random(seed)
    cfg = FontHeadingConfig(sample_interval=rng.choice([1, 2, 3, 5]), min_delta=rng.choice([0.5, 1.5, 3.0]))
    pages = [_Page(n, _random_page(rng, n), _Tracker()) for n in range(1, rng.randint(1, 30) + 1)]

    assert _detect(pages, cfg) == _old_detect(pages, cfg)


def test_the_random_documents_exercise_filtering_and_deduplication() -> None:
    """Guards the oracle above: it must see real headings, filtered noise and a dropped running header."""
    found: set[str] = set()
    dropped_header = False
    for seed in range(60):
        rng = random.Random(seed)
        cfg = FontHeadingConfig(sample_interval=rng.choice([1, 2, 3, 5]), min_delta=rng.choice([0.5, 1.5, 3.0]))
        pages = [_Page(n, _random_page(rng, n), _Tracker()) for n in range(1, rng.randint(1, 30) + 1)]
        titles = {h.title for h in _detect(pages, cfg)}
        found |= titles
        dropped_header |= len(pages) >= 4 and "Annual Report" not in titles
    assert {"Introduction", "Methods"} <= found
    assert not {"12", "...", "A", "x" * 130} & found
    assert dropped_header


def test_noise_pattern_still_drops_punctuation_and_digit_runs() -> None:
    assert _NOISE_PATTERN.match("1.2 …") and not _NOISE_PATTERN.match("1.2 Scope")


def _parse(pages: list[_Page], max_pages: int | None = None) -> PDFParseResult:
    parser = PDFPlumberParser(extract_tables=False, extract_bookmarks=False, max_pages=max_pages)
    with patch("pdfplumber.open") as opened:
        opened.return_value.__enter__.return_value.pages = pages
        return parser.parse_sync("unused.pdf")


def test_parse_holds_the_sample_plus_one_page_and_reads_each_page_once() -> None:
    tracker = _Tracker()
    pages = _doc(40, tracker)  # sample_interval 5: pages 1, 6, 11, ... 36 are sampled

    result = _parse(pages)

    assert [h.title for h in result.headings] == [f"Section {n}" for n in range(1, 41)]
    assert tracker.max_loaded <= 8 + 1  # the sample plus the page in hand; the old two-pass read held all 40
    assert set(tracker.loads.values()) == {1}
    assert tracker.loaded == set()


def test_pages_beyond_max_pages_are_never_read_for_headings() -> None:
    tracker = _Tracker()
    pages = _doc(12, tracker)

    result = _parse(pages, max_pages=4)

    assert [h.page_num for h in result.headings] == [1, 2, 3, 4]
    assert set(tracker.loads) == {1, 2, 3, 4}


def test_repeat_filter_counts_the_pages_parsed_not_the_pages_in_the_file() -> None:
    """A title on 2 of the 4 parsed pages is a running header, though it is on 2 of the file's 12."""
    pages = _doc(12, _Tracker(), heading_pages=0)
    for page in pages[:2]:
        page._chars += _line("Running Title", 14.0, 10.0)

    kept = [h.title for h in _parse(pages, max_pages=4).headings]
    whole = [h.title for h in _parse(pages).headings]

    assert "Running Title" not in kept
    assert "Running Title" in whole


def test_feed_before_any_heading_size_exists_reads_nothing() -> None:
    tracker = _Tracker()
    pages = [_Page(n, [_char("x", 10.0, float(i)) for i in range(50)], tracker) for n in range(1, 11)]

    collector = FontHeadingCollector(cast("list[Page]", pages), FontHeadingConfig(sample_interval=5))
    loaded_by_sampling = set(tracker.loaded)
    for page in pages:
        collector.feed(cast("Page", page))

    assert collector.headings() == []
    assert tracker.loaded == loaded_by_sampling == {1, 6}


def test_after_a_failure_the_remaining_pages_are_not_read_for_headings() -> None:
    tracker = _Tracker()
    pages = _doc(8, tracker)
    pages[2]._chars = cast("list[_PdfChar]", None)  # reading this page's characters fails (None is not iterable)
    collector = FontHeadingCollector(cast("list[Page]", pages[:1]), FontHeadingConfig(sample_interval=100))
    tracker.loaded.clear()
    tracker.loads.clear()

    for page in pages:
        collector.feed(cast("Page", page))

    assert collector.headings() == []
    assert set(tracker.loads) == {1, 2, 3}  # pages 4 to 8 were never read once page 3 had failed


def test_stop_set_before_the_first_page_reads_no_page() -> None:
    tracker = _Tracker()
    stop = threading.Event()
    stop.set()
    parser = PDFPlumberParser(extract_tables=False, extract_bookmarks=False, heading_detection="bookmarks")

    with patch("pdfplumber.open") as opened:
        opened.return_value.__enter__.return_value.pages = _doc(5, tracker)
        with pytest.raises(PDFParseCancelledError):
            parser.parse_sync("unused.pdf", stop)

    assert not tracker.loads


def test_stop_set_mid_parse_ends_at_the_next_page_and_frees_the_current_one() -> None:
    tracker = _Tracker()
    stop = threading.Event()
    pages = _doc(6, tracker)
    pages[2]._on_text = stop  # page 3 asks to stop while it is being read
    parser = PDFPlumberParser(extract_tables=False, extract_bookmarks=False, heading_detection="bookmarks")

    with patch("pdfplumber.open") as opened:
        opened.return_value.__enter__.return_value.pages = pages
        with pytest.raises(PDFParseCancelledError):
            parser.parse_sync("unused.pdf", stop)

    assert set(tracker.loads) == {1, 2, 3}
    assert tracker.loaded == set()


async def _await_flag(flag: threading.Event, seconds: float) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if flag.is_set():
            return True
        await asyncio.sleep(0.02)
    return flag.is_set()


@pytest.mark.asyncio
async def test_a_cancelled_extraction_stops_the_parse_thread(tmp_path) -> None:
    """The fetch timeout cancels the awaiting task; the thread must notice instead of finishing the document."""
    pdf_file = tmp_path / "slow.pdf"
    pdf_file.write_bytes(b"%PDF-1.4")
    started, saw_stop = threading.Event(), threading.Event()

    def slow_parse(_self: PDFPlumberParser, _path: str, stop: threading.Event | None = None) -> None:
        started.set()
        deadline = time.monotonic() + 10.0
        while stop is not None and not stop.is_set() and time.monotonic() < deadline:
            time.sleep(0.01)
        if stop is not None and stop.is_set():
            saw_stop.set()
        raise PDFParseCancelledError

    with patch.object(PDFPlumberParser, "parse_sync", slow_parse):
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(extract_pdf_content(str(pdf_file)), timeout=0.3)
        assert started.is_set()
        assert await _await_flag(saw_stop, 2.0)


@pytest.mark.asyncio
@pytest.mark.parametrize("entry", ["parse", "parse_with_tables"])
async def test_a_cancelled_parser_call_stops_the_parse_thread(tmp_path, entry: str) -> None:
    """Both async entry points share the thread hop, so both honour cancellation."""
    pdf_file = tmp_path / "slow.pdf"
    pdf_file.write_bytes(b"%PDF-1.4")
    saw_stop = threading.Event()

    def slow_parse(_self: PDFPlumberParser, _path: str, stop: threading.Event | None = None) -> None:
        deadline = time.monotonic() + 10.0
        while stop is not None and not stop.is_set() and time.monotonic() < deadline:
            time.sleep(0.01)
        if stop is not None and stop.is_set():
            saw_stop.set()
        raise PDFParseCancelledError

    with patch.object(PDFPlumberParser, "parse_sync", slow_parse):
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(getattr(PDFPlumberParser(), entry)(str(pdf_file)), timeout=0.3)
        assert await _await_flag(saw_stop, 2.0)
