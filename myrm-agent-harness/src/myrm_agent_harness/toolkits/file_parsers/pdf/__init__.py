"""PDF parsing domain: pdfplumber text/table parser, smart extraction, headings, heuristic tables.

[INPUT]
- PDF files (any encoding / layout), including scanned PDFs (sparse text layer).
- Table extraction config + OCR language for the scanned-PDF fallback.

[OUTPUT]
- Aggregate facade re-exporting every public name of the ``pdf`` subpackage:
  - pdf: PDFPlumberParser (text layout preservation + Markdown tables)
  - pdf_content_extractor: Smart PDF extraction orchestrator
    (Text / Hybrid / Image strategy + OCR fallback)
  - pdf_smart: SmartPDFParser adapter (registered as the default ``get_parser(".pdf")``)
  - pdf_bookmarks: bookmark extraction and generic-title quality gate
  - pdf_font_heading: font-based heading detection for bookmark-less PDFs, collected page by page during the parse
  - pdf_numbering: clause-numbering detection with precision guards
  - pdf_heading_pipeline: heading fusion and in-place placement
  - pdf_cross_page: cross-page table stitching
  - pdf_heuristic_table: heuristic table extractor for borderless forms

[POS]
Framework generic file-parsing capability. PDF parsing is one coherent domain
with per-source modules sharing extraction primitives, so they stay co-located
under one facade.
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from myrm_agent_harness.toolkits.file_parsers.pdf.pdf import PDFPlumberParser
    from myrm_agent_harness.toolkits.file_parsers.pdf.pdf_bookmarks import bookmarks_are_degenerate, extract_bookmarks
    from myrm_agent_harness.toolkits.file_parsers.pdf.pdf_content_extractor import (
        PDFExtractConfig,
        PDFExtractResult,
        PDFImageContent,
        extract_pdf_content,
    )
    from myrm_agent_harness.toolkits.file_parsers.pdf.pdf_cross_page import stitch_cross_page_tables
    from myrm_agent_harness.toolkits.file_parsers.pdf.pdf_font_heading import (
        DetectedHeading,
        FontHeadingCollector,
        FontHeadingConfig,
    )
    from myrm_agent_harness.toolkits.file_parsers.pdf.pdf_heading_pipeline import (
        build_numbering_cues,
        fuse_headings,
        insert_headings_into_page_text,
    )
    from myrm_agent_harness.toolkits.file_parsers.pdf.pdf_heuristic_table import extract_heuristic_tables_from_words
    from myrm_agent_harness.toolkits.file_parsers.pdf.pdf_numbering import (
        NumberingHeading,
        NumberingHeadingConfig,
        detect_numbering_headings,
        filter_repeated_titles,
        normalize_heading_title,
    )
    from myrm_agent_harness.toolkits.file_parsers.pdf.pdf_smart import SmartPDFParser

_EXPORTS: dict[str, tuple[str, str]] = {
    "DetectedHeading": ("myrm_agent_harness.toolkits.file_parsers.pdf.pdf_font_heading", "DetectedHeading"),
    "FontHeadingCollector": ("myrm_agent_harness.toolkits.file_parsers.pdf.pdf_font_heading", "FontHeadingCollector"),
    "FontHeadingConfig": ("myrm_agent_harness.toolkits.file_parsers.pdf.pdf_font_heading", "FontHeadingConfig"),
    "NumberingHeading": ("myrm_agent_harness.toolkits.file_parsers.pdf.pdf_numbering", "NumberingHeading"),
    "NumberingHeadingConfig": ("myrm_agent_harness.toolkits.file_parsers.pdf.pdf_numbering", "NumberingHeadingConfig"),
    "PDFExtractConfig": ("myrm_agent_harness.toolkits.file_parsers.pdf.pdf_content_extractor", "PDFExtractConfig"),
    "PDFExtractResult": ("myrm_agent_harness.toolkits.file_parsers.pdf.pdf_content_extractor", "PDFExtractResult"),
    "PDFImageContent": ("myrm_agent_harness.toolkits.file_parsers.pdf.pdf_content_extractor", "PDFImageContent"),
    "PDFPlumberParser": ("myrm_agent_harness.toolkits.file_parsers.pdf.pdf", "PDFPlumberParser"),
    "SmartPDFParser": ("myrm_agent_harness.toolkits.file_parsers.pdf.pdf_smart", "SmartPDFParser"),
    "bookmarks_are_degenerate": ("myrm_agent_harness.toolkits.file_parsers.pdf.pdf_bookmarks", "bookmarks_are_degenerate"),
    "build_numbering_cues": ("myrm_agent_harness.toolkits.file_parsers.pdf.pdf_heading_pipeline", "build_numbering_cues"),
    "detect_numbering_headings": ("myrm_agent_harness.toolkits.file_parsers.pdf.pdf_numbering", "detect_numbering_headings"),
    "extract_bookmarks": ("myrm_agent_harness.toolkits.file_parsers.pdf.pdf_bookmarks", "extract_bookmarks"),
    "extract_heuristic_tables_from_words": ("myrm_agent_harness.toolkits.file_parsers.pdf.pdf_heuristic_table", "extract_heuristic_tables_from_words"),
    "extract_pdf_content": ("myrm_agent_harness.toolkits.file_parsers.pdf.pdf_content_extractor", "extract_pdf_content"),
    "filter_repeated_titles": ("myrm_agent_harness.toolkits.file_parsers.pdf.pdf_numbering", "filter_repeated_titles"),
    "fuse_headings": ("myrm_agent_harness.toolkits.file_parsers.pdf.pdf_heading_pipeline", "fuse_headings"),
    "insert_headings_into_page_text": ("myrm_agent_harness.toolkits.file_parsers.pdf.pdf_heading_pipeline", "insert_headings_into_page_text"),
    "normalize_heading_title": ("myrm_agent_harness.toolkits.file_parsers.pdf.pdf_numbering", "normalize_heading_title"),
    "stitch_cross_page_tables": ("myrm_agent_harness.toolkits.file_parsers.pdf.pdf_cross_page", "stitch_cross_page_tables"),
}

__all__ = [
    "DetectedHeading",
    "FontHeadingCollector",
    "FontHeadingConfig",
    "NumberingHeading",
    "NumberingHeadingConfig",
    "PDFExtractConfig",
    "PDFExtractResult",
    "PDFImageContent",
    "PDFPlumberParser",
    "SmartPDFParser",
    "bookmarks_are_degenerate",
    "build_numbering_cues",
    "detect_numbering_headings",
    "extract_bookmarks",
    "extract_heuristic_tables_from_words",
    "extract_pdf_content",
    "filter_repeated_titles",
    "fuse_headings",
    "insert_headings_into_page_text",
    "normalize_heading_title",
    "stitch_cross_page_tables",
]


def __getattr__(name: str) -> object:
    try:
        module_name, attr_name = _EXPORTS[name]
    except KeyError as exc:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}") from exc

    value = getattr(import_module(module_name), attr_name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(__all__ + [name for name in globals() if not name.startswith("_")]))
