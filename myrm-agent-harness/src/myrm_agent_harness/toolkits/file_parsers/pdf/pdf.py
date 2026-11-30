"""PDFPlumberParser: text/table parsing with structure resolution.

[INPUT]
- base::FileParser (POS: File parser base classes and data structures)
- base::PDFHeading (POS: File parser base classes and data structures)
- base::PDFParseResult (POS: File parser base classes and data structures)
- base::PDFTable (POS: File parser base classes and data structures)
- pdf_bookmarks::extract_bookmarks (POS: Bookmark source of the PDF heading pipeline, owning outline walking and page resolution)
- pdf_bookmarks::bookmarks_are_degenerate (POS: Bookmark source of the PDF heading pipeline, owning outline walking and page resolution)
- pdf_cross_page::stitch_cross_page_tables (POS: Cross-page table stitching for boundary table fragments with precision-first guards)
- pdf_font_heading::FontHeadingCollector (POS: Font-based heading detection for PDFs without bookmarks, fed page by page while the parser holds the page)
- pdf_heading_pipeline::build_numbering_cues (POS: Heading fusion and in-place placement for PDF page text)
- pdf_heading_pipeline::fuse_headings (POS: Heading fusion and in-place placement for PDF page text)
- pdf_heading_pipeline::insert_headings_into_page_text (POS: Heading fusion and in-place placement for PDF page text)
- pdf_numbering::detect_numbering_headings (POS: Clause-numbering heading detection for bookmark-less PDFs with precision-first guards (第X章/节/条, 一、, （一）, 1.1.1, 1., ①).)
- pdf_numbering::filter_repeated_titles (POS: Clause-numbering heading detection for bookmark-less PDFs with precision-first guards (第X章/节/条, 一、, （一）, 1.1.1, 1., ①).)
- pdf_tables::extract_page_tables (POS: Table extraction, stitching finalization and Markdown/L0 rendering for PDF pages)
- pdf_tables::finalize_tables (POS: Table extraction, stitching finalization and Markdown/L0 rendering for PDF pages)
- pdfplumber.PDF / pdfplumber.page.Page: document and page objects

[OUTPUT]
- PDFPlumberParser: PDF parser with layout text, Markdown tables, cross-page
  stitching and bookmark/numbering/font heading resolution
- PDFParseCancelledError: raised inside the parse thread once the caller's ``stop`` flag is set
- run_stoppable: runs a blocking parse on a worker thread and sets its ``stop`` flag when the caller is cancelled
- count_content_chars: Length of page text without the parser's ``[Page N]`` marker lines

[POS]
pdfplumber-based PDF parser orchestrator: sequential page parsing,
heading composition, cross-page stitching and text/table merging, with an
optional physical ``max_pages`` slice. Owns the page-marker format and the
matching helper that tells real content from markers. Each page is laid out
once and closed right after it is read; the font headings are collected in
that same walk, so a document without bookmarks costs the sampled pages plus
one page of memory, and the slice bounds the heading work as it bounds the text.
A thread cannot be interrupted from outside, so the caller that stopped waiting
sets ``stop`` and the parse ends at the next page boundary.
"""

from __future__ import annotations

import asyncio
import logging
import re
import threading
import typing
from collections import defaultdict
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from myrm_agent_harness.toolkits.file_parsers.base import (
    FileParser,
    PDFHeading,
    PDFParseResult,
    PDFTable,
)
from myrm_agent_harness.toolkits.file_parsers.pdf.pdf_bookmarks import (
    bookmarks_are_degenerate,
    extract_bookmarks,
)
from myrm_agent_harness.toolkits.file_parsers.pdf.pdf_cross_page import (
    stitch_cross_page_tables,
)
from myrm_agent_harness.toolkits.file_parsers.pdf.pdf_font_heading import FontHeadingCollector
from myrm_agent_harness.toolkits.file_parsers.pdf.pdf_heading_pipeline import (
    build_numbering_cues,
    fuse_headings,
    insert_headings_into_page_text,
)
from myrm_agent_harness.toolkits.file_parsers.pdf.pdf_numbering import (
    detect_numbering_headings,
    filter_repeated_titles,
)
from myrm_agent_harness.toolkits.file_parsers.pdf.pdf_tables import (
    extract_page_tables,
    finalize_tables,
)

if TYPE_CHECKING:
    import pdfplumber.page
    from pdfplumber.pdf import PDF

logger = logging.getLogger(__name__)

_PAGE_MARKER_LINE = re.compile(r"^\[Page \d+\][ \t\r]*$", re.MULTILINE)
_PAGE_SECTION = re.compile(r"^\[Page (\d+)\][ \t\r]*$", re.MULTILINE)


class PDFParseCancelledError(Exception):
    """The caller set its ``stop`` flag, so the parse ended at a page boundary instead of finishing."""


async def run_stoppable[T](work: Callable[[threading.Event], T]) -> T:
    """Run ``work(stop)`` on a worker thread; cancelling the caller (fetch timeout, stopped task) sets ``stop``.

    A thread cannot be interrupted from outside, so the work checks the flag between pages instead of finishing a
    document nobody waits for.
    """
    stop = threading.Event()
    try:
        return await asyncio.to_thread(work, stop)
    except asyncio.CancelledError:
        stop.set()
        raise


def count_content_chars(text: str) -> int:
    """Length of ``text`` without its standalone ``[Page N]`` marker lines.

    The parser writes one marker per page, blank pages included, because table
    placement relies on list position. Callers asking whether a PDF carries real
    text must not count them: a few dozen blank pages already outweigh any
    sparse-text threshold.
    """
    return len(_PAGE_MARKER_LINE.sub("", text).strip())


def pages_without_text(text: str) -> list[int]:
    """1-based pages whose body carries no text at all, in ascending order.

    A scanned page has no text objects, so its body is empty; a sparse but real page
    still yields characters. That makes emptiness — not a density threshold — the
    precise signal, and keeps the caller from accusing a readable page of being a scan.
    Empty list when the text carries no page markers.
    """
    return [page for page in _page_numbers(text) if page not in pages_with_text(text)]


def pages_with_text(text: str) -> set[int]:
    """1-based pages whose body carries any text at all.

    A page that failed OCR leaves no marker behind, so a caller holding the page set it
    actually delivered must compare against this set rather than against the markers the
    text happens to contain.
    """
    present: set[int] = set()
    matches = list(_PAGE_SECTION.finditer(text))
    for index, match in enumerate(matches):
        body_start = match.end()
        body_end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        if text[body_start:body_end].strip():
            present.add(int(match.group(1)))
    return present


def _page_numbers(text: str) -> list[int]:
    """1-based page numbers carrying a marker, in ascending order."""
    return [int(match.group(1)) for match in _PAGE_SECTION.finditer(text)]


class PDFPlumberParser(FileParser):
    """PDF file parser using pdfplumber.

    Features:
    - Sequential page-by-page text extraction with layout preservation and immediate page release
    - Table extraction with Markdown formatting
    - Bookmark/outline extraction with nested hierarchy
    - Numbering/font heading fallback when bookmarks are absent or generic
    - Cross-page table stitching for tables split by page breaks
    """

    def __init__(
        self,
        extract_tables: bool = True,
        extract_bookmarks: bool = True,
        table_settings: dict[str, str | int] | None = None,
        table_format: Literal["inline", "placeholder"] = "inline",
        heading_detection: Literal["bookmarks", "font", "auto"] = "auto",
        max_pages: int | None = None,
        stitch_tables: bool = True,
    ):
        self._extract_tables = extract_tables
        self._should_extract_bookmarks = extract_bookmarks
        self._table_format = table_format
        self._heading_detection = heading_detection
        self._max_pages = max_pages
        self._stitch_tables = stitch_tables
        self._table_settings = table_settings or {
            "vertical_strategy": "lines",
            "horizontal_strategy": "lines",
            "intersection_tolerance": 3,
            "snap_tolerance": 3,
            "join_tolerance": 3,
        }

    async def parse(self, file_path: str) -> str:
        """Parse PDF file and return text (including tables as Markdown)"""
        path = Path(file_path)
        if not path.exists():
            raise FileNotFoundError(f"File not found: {file_path}")

        result = await run_stoppable(lambda stop: self.parse_sync(file_path, stop))

        logger.info(
            "PDF parsing completed: %s, length: %d chars, tables: %d, pages: %s",
            path.name,
            len(result.text),
            len(result.tables),
            result.metadata.get("page_count", "unknown"),
        )

        return result.text

    async def parse_with_tables(self, file_path: str) -> PDFParseResult:
        """Parse PDF and return structured result (text + tables + metadata)"""
        path = Path(file_path)
        if not path.exists():
            raise FileNotFoundError(f"File not found: {file_path}")

        result = await run_stoppable(lambda stop: self.parse_sync(file_path, stop))
        logger.info("PDF parsing with tables completed: %s", path.name)
        return result

    def parse_sync(self, file_path: str, stop: threading.Event | None = None) -> PDFParseResult:
        """Synchronously parse PDF (core logic)

        Public sync interface for use in thread pools or non-async contexts.
        For async usage, prefer `parse()` or `parse_with_tables()`.

        ``stop`` is checked before each page; once set, the parse raises ``PDFParseCancelledError``. A caller that gave up
        on the result sets it so the thread stops using CPU for a document nobody waits for.
        """
        try:
            import pdfplumber
        except ImportError as e:
            raise ImportError("pdfplumber is not installed. Run: uv add pdfplumber") from e

        all_tables: list[PDFTable] = []
        failed_pages: list[int] = []
        page_texts: dict[int, str] = {}
        page_errors: dict[int, str] = {}

        with pdfplumber.open(file_path) as pdf:
            page_count = len(pdf.pages)
            pages_to_process = pdf.pages[: self._max_pages] if self._max_pages is not None else pdf.pages
            process_count = len(pages_to_process)
            page_heights = _numeric_page_heights(pages_to_process)

            bookmark_headings = self._resolve_bookmark_headings(pdf)
            font_collector = self._font_heading_collector(pages_to_process, bookmark_headings)

            page_results = self._parse_sequential(pages_to_process, font_collector, stop)

            for page_num, (text, tables, error) in enumerate(page_results, start=1):
                if error:
                    failed_pages.append(page_num)
                    page_errors[page_num] = error
                    logger.warning("Page %d parsing failed: %s", page_num, error)
                page_texts[page_num] = text
                for table in tables:
                    table.page_number = page_num
                    all_tables.append(table)

            if self._stitch_tables and all_tables:
                all_tables = stitch_cross_page_tables(all_tables, page_heights)
            finalize_tables(all_tables)

            font_headings = (
                [PDFHeading(level=h.level, title=h.title, page_num=h.page_num) for h in font_collector.headings()]
                if font_collector
                else []
            )
            headings = self._resolve_headings(bookmark_headings, font_headings, page_texts, process_count)
            headings_by_page: dict[int, list[PDFHeading]] = defaultdict(list)
            for heading in headings:
                headings_by_page[heading.page_num].append(heading)

            text_parts: list[str] = []
            for page_num in range(1, process_count + 1):
                body = page_texts.get(page_num, "")
                if page_num in page_errors:
                    body = f"[Parsing Error: {page_errors[page_num]}]"
                inserted = insert_headings_into_page_text(body, headings_by_page.get(page_num, []))
                text_parts.append(f"[Page {page_num}]\n{inserted}")

            metadata: dict[str, str | int] = {
                "page_count": page_count,
                "parsed_pages": process_count,
                "table_count": len(all_tables),
                "failed_pages": len(failed_pages),
                "parser": "pdfplumber",
            }

            final_text = self._merge_text_and_tables(text_parts, all_tables)

            return PDFParseResult(text=final_text, tables=all_tables, metadata=metadata, headings=headings)

    def _resolve_bookmark_headings(self, pdf: PDF) -> list[PDFHeading]:
        """Bookmarks are authoritative; generic exporter titles fall back to detection."""
        if not self._should_extract_bookmarks or self._heading_detection not in ("bookmarks", "auto"):
            return []

        bookmarks = extract_bookmarks(pdf)
        if bookmarks and bookmarks_are_degenerate(bookmarks):
            logger.info("PDF bookmarks carry no structure (generic exporter titles); using detection")
            return []
        return bookmarks

    def _font_heading_collector(
        self,
        pages: list[pdfplumber.page.Page],
        bookmarks: list[PDFHeading],
    ) -> FontHeadingCollector | None:
        """Font-size heading detection over the parsed slice, used only when bookmarks carry no structure."""
        if bookmarks or self._heading_detection not in ("font", "auto"):
            return None
        return FontHeadingCollector(pages)

    def _resolve_headings(
        self,
        bookmark_headings: list[PDFHeading],
        font_headings: list[PDFHeading],
        page_texts: dict[int, str],
        process_count: int,
    ) -> list[PDFHeading]:
        """Compose the document structure from bookmarks or detection sources."""
        if bookmark_headings:
            return bookmark_headings
        if self._heading_detection not in ("font", "auto"):
            return []

        numbering = detect_numbering_headings(
            [page_texts.get(page_num, "") for page_num in range(1, process_count + 1)],
            cue_titles=build_numbering_cues(font_headings),
        )
        if numbering:
            numbering = filter_repeated_titles(numbering, process_count)
        return fuse_headings(numbering, font_headings)

    def _parse_sequential(
        self,
        pages: list[pdfplumber.page.Page],
        font_collector: FontHeadingCollector | None,
        stop: threading.Event | None,
    ) -> typing.Iterator[tuple[str, list[PDFTable], str | None]]:
        """Sequential parsing (page by page) with streaming output.

        The font headings are read here, from the page the text is being extracted from, so the page's layout is
        computed once and the page can be closed as soon as it is done.
        """
        for page in pages:
            if stop is not None and stop.is_set():
                raise PDFParseCancelledError
            try:
                if font_collector is not None:
                    font_collector.feed(page)
                text = page.extract_text(x_tolerance_ratio=0.15) or ""
                tables: list[PDFTable] = []
                if self._extract_tables:
                    tables = extract_page_tables(page, self._table_settings)
                yield (text, tables, None)
            except Exception as e:
                yield ("", [], f"{type(e).__name__}: {e}")
            finally:
                if hasattr(page, "close"):
                    page.close()  # Free cached page data immediately to prevent OOM on large PDFs

    def _merge_text_and_tables(
        self,
        text_parts: list[str],
        tables: list[PDFTable],
    ) -> str:
        """Merge text and tables (generate final output with Markdown tables)"""
        tables_by_page: dict[int, list[PDFTable]] = {}
        for table in tables:
            tables_by_page.setdefault(table.page_number, []).append(table)

        merged: list[str] = []
        for i, text in enumerate(text_parts, start=1):
            merged.append(text)
            if i in tables_by_page:
                for table in tables_by_page[i]:
                    if self._table_format == "placeholder":
                        # Encapsulation mode: replace with unique ID for anti-fragmentation
                        merged.append(f"\n[TABLE_CAPSULE: {table.id}]\n{table.summary_l0}\n")
                    else:
                        # Inline mode: render the Markdown table in place
                        merged.append(f"\n{table.markdown}\n")

        return "\n\n".join(merged)

    @property
    def supported_extensions(self) -> list[str]:
        return [".pdf"]


def _numeric_page_heights(pages: list[pdfplumber.page.Page]) -> dict[int, float]:
    """1-based page heights; non-numeric test doubles are skipped."""
    heights: dict[int, float] = {}
    for page_num, page in enumerate(pages, start=1):
        value = getattr(page, "height", None)
        if isinstance(value, (int, float)) and value > 0:
            heights[page_num] = float(value)
    return heights
