"""File parsers toolkit.

Provides parsers for various file formats:
- PDF (pdfplumber, core dep): Text + table extraction with Markdown output
- Word (python-docx, `[file-parsers]`): DOCX files with headings, lists, and tables (merged-cell dedup) in document order
- Excel (openpyxl, `[file-parsers]`): XLSX files with merged cells support
- PowerPoint (python-pptx, `[file-parsers]`): PPTX files with slide text, tables, and notes
- PDF page render fallback (pypdfium2 via pdfplumber transitive dependency)
- Text: Plain text and Markdown files
- Jupyter Notebook (stdlib json): IPYNB cell extraction (Markdown/code/raw)
- Legacy formats (.doc/.xls/.ppt): OLE2 detection with soffice auto-conversion


[INPUT]
- base::FileParser, PDFParseResult, PDFTable (POS: parser abstract base and PDF result models)
- docx::DocxParser (POS: Word document parser)
- excel::ExcelParser (POS: Excel file parser)
- pptx::PptxParser (POS: PowerPoint document parser)
- pdf::PDFPlumberParser (POS: PDF parser using pdfplumber)
- pdf.pdf_content_extractor::PDFExtractConfig, PDFExtractResult, PDFImageContent, extract_pdf_content (POS: PDF content extraction)
- pdf.pdf_smart::SmartPDFParser (POS: PDF parser adapter over the smart extraction orchestrator. Returns plain text with tables rendered inline; scanned PDFs (sparse text layer) are OCR'd so text-only consumers (@-mentions, wiki imports, web downloads) read them too)
- text::TextParser (POS: plain text and Markdown parser)
- text_decoding::TextDecodingError, decode_text_bytes, read_text_file (POS: file bytes to text in UTF-8, a Unicode BOM encoding or an identifiable legacy encoding such as GBK)
- ipynb::IpynbParser (POS: Jupyter Notebook parser)
[OUTPUT]
- FileParser, PDFPlumberParser, DocxParser, ExcelParser, PptxParser, TextParser, IpynbParser: parser classes
- decode_text_bytes, read_text_file, TextDecodingError: text bytes or a text file to str for callers that do their own file handling; bytes that are binary or in an unidentifiable encoding raise TextDecodingError
- LegacyFormatParser: OLE2 legacy format parser with soffice auto-conversion
- PDFParseResult, PDFTable, PDFHeading: PDF-specific result models
- PDFExtractConfig, PDFExtractResult, PDFImageContent, extract_pdf_content: PDF extraction utilities
- SmartPDFParser: PDF parser with text/table extraction + OCR fallback (default for get_parser(".pdf"))
- get_parser: parser lookup by file extension (content sniff as fallback)
- get_file_type, is_supported, supported_extensions: file type of a path, whether a parser exists for it and which extensions have one

[POS]
File parsers toolkit entry point. Aggregates all file format parsers and resolves the parser
of a file with get_parser() (by extension, content sniff as fallback).
"""

from __future__ import annotations

import asyncio
import logging
import shutil
import subprocess
import tempfile
from importlib import import_module
from pathlib import Path
from typing import TYPE_CHECKING

from .base import FileParser

if TYPE_CHECKING:
    from myrm_agent_harness.toolkits.file_parsers.base import (
        PDFHeading,
        PDFParseResult,
        PDFTable,
    )
    from myrm_agent_harness.toolkits.file_parsers.docx import DocxParser
    from myrm_agent_harness.toolkits.file_parsers.excel import ExcelParser
    from myrm_agent_harness.toolkits.file_parsers.ipynb import IpynbParser
    from myrm_agent_harness.toolkits.file_parsers.ocr import OCRLine, OCRParser, OCRResult
    from myrm_agent_harness.toolkits.file_parsers.pdf import PDFPlumberParser
    from myrm_agent_harness.toolkits.file_parsers.pdf.pdf_content_extractor import (
        PDFExtractConfig,
        PDFExtractResult,
        PDFImageContent,
        extract_pdf_content,
    )
    from myrm_agent_harness.toolkits.file_parsers.pdf.pdf_smart import SmartPDFParser
    from myrm_agent_harness.toolkits.file_parsers.pptx import PptxParser
    from myrm_agent_harness.toolkits.file_parsers.text import TextParser
    from myrm_agent_harness.toolkits.file_parsers.text_decoding import (
        TextDecodingError,
        decode_text_bytes,
        read_text_file,
    )

__all__ = [
    "DocxParser",
    "ExcelParser",
    "FileParser",
    "IpynbParser",
    "LegacyFormatParser",
    "OCRLine",
    "OCRParser",
    "OCRResult",
    "PDFExtractConfig",
    "PDFExtractResult",
    "PDFHeading",
    "PDFImageContent",
    "PDFParseResult",
    "PDFPlumberParser",
    "PDFTable",
    "PptxParser",
    "SmartPDFParser",
    "TextDecodingError",
    "TextParser",
    "decode_text_bytes",
    "extract_pdf_content",
    "get_file_type",
    "get_parser",
    "is_supported",
    "read_text_file",
    "supported_extensions",
]

_EXPORTS: dict[str, tuple[str, str]] = {
    "DocxParser": ("myrm_agent_harness.toolkits.file_parsers.docx", "DocxParser"),
    "ExcelParser": ("myrm_agent_harness.toolkits.file_parsers.excel", "ExcelParser"),
    "IpynbParser": ("myrm_agent_harness.toolkits.file_parsers.ipynb", "IpynbParser"),
    "OCRLine": ("myrm_agent_harness.toolkits.file_parsers.ocr", "OCRLine"),
    "OCRParser": ("myrm_agent_harness.toolkits.file_parsers.ocr", "OCRParser"),
    "OCRResult": ("myrm_agent_harness.toolkits.file_parsers.ocr", "OCRResult"),
    "PDFExtractConfig": (
        "myrm_agent_harness.toolkits.file_parsers.pdf.pdf_content_extractor",
        "PDFExtractConfig",
    ),
    "PDFExtractResult": (
        "myrm_agent_harness.toolkits.file_parsers.pdf.pdf_content_extractor",
        "PDFExtractResult",
    ),
    "PDFHeading": ("myrm_agent_harness.toolkits.file_parsers.base", "PDFHeading"),
    "PDFImageContent": (
        "myrm_agent_harness.toolkits.file_parsers.pdf.pdf_content_extractor",
        "PDFImageContent",
    ),
    "PDFParseResult": ("myrm_agent_harness.toolkits.file_parsers.base", "PDFParseResult"),
    "PDFPlumberParser": ("myrm_agent_harness.toolkits.file_parsers.pdf", "PDFPlumberParser"),
    "PDFTable": ("myrm_agent_harness.toolkits.file_parsers.base", "PDFTable"),
    "PptxParser": ("myrm_agent_harness.toolkits.file_parsers.pptx", "PptxParser"),
    "SmartPDFParser": ("myrm_agent_harness.toolkits.file_parsers.pdf.pdf_smart", "SmartPDFParser"),
    "TextDecodingError": ("myrm_agent_harness.toolkits.file_parsers.text_decoding", "TextDecodingError"),
    "TextParser": ("myrm_agent_harness.toolkits.file_parsers.text", "TextParser"),
    "decode_text_bytes": ("myrm_agent_harness.toolkits.file_parsers.text_decoding", "decode_text_bytes"),
    "extract_pdf_content": (
        "myrm_agent_harness.toolkits.file_parsers.pdf.pdf_content_extractor",
        "extract_pdf_content",
    ),
    "read_text_file": ("myrm_agent_harness.toolkits.file_parsers.text_decoding", "read_text_file"),
}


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


# ====================== Legacy Format Support ======================

_logger = logging.getLogger(__name__)

# OLE2 Compound Binary File magic bytes (shared by .doc, .xls, .ppt)
_OLE2_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"

_LEGACY_TO_MODERN: dict[str, str] = {
    ".doc": ".docx",
    ".xls": ".xlsx",
    ".ppt": ".pptx",
}


class LegacyFormatParser(FileParser):
    """Parser for legacy Office formats (.doc/.xls/.ppt) via soffice conversion.

    python-docx/openpyxl/python-pptx only support the modern Open XML formats.
    Legacy OLE2 files (pre-2007) must be converted first.  This parser detects
    the OLE2 magic number and converts via ``soffice --headless`` before
    delegating to the corresponding modern parser.
    """

    def __init__(self, target_ext: str, delegate: FileParser) -> None:
        self._target_ext = target_ext
        self._delegate = delegate

    async def parse(self, file_path: str) -> str:
        path = Path(file_path)
        if not path.exists():
            raise FileNotFoundError(f"File not found: {file_path}")

        if self._is_ole2(path):
            converted = await self._convert_with_soffice(path)
            if converted is None:
                raise RuntimeError(
                    f"Cannot parse legacy {path.suffix} file: soffice is not available. "
                    f"Please convert to {self._target_ext} first, or install LibreOffice."
                )
            try:
                return await self._delegate.parse(str(converted))
            finally:
                shutil.rmtree(converted.parent, ignore_errors=True)

        return await self._delegate.parse(file_path)

    def _is_ole2(self, path: Path) -> bool:
        """Check whether the file starts with OLE2 magic bytes."""
        try:
            with path.open("rb") as f:
                header = f.read(8)
            return header == _OLE2_MAGIC
        except OSError:
            return False

    async def _convert_with_soffice(self, path: Path) -> Path | None:
        """Convert OLE2 file to modern format using soffice headless."""
        soffice = shutil.which("soffice")
        if soffice is None:
            return None

        tmpdir = Path(tempfile.mkdtemp(prefix="legacy_convert_"))
        fmt_map = {".docx": "docx", ".xlsx": "xlsx", ".pptx": "pptx"}
        out_fmt = fmt_map.get(self._target_ext, "docx")

        try:
            proc = await asyncio.create_subprocess_exec(
                soffice,
                "--headless",
                "--convert-to",
                out_fmt,
                "--outdir",
                str(tmpdir),
                str(path),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            _, stderr = await asyncio.wait_for(proc.communicate(), timeout=60)
            if proc.returncode != 0:
                _logger.warning(
                    "soffice exited with code %d for %s: %s",
                    proc.returncode,
                    path.name,
                    stderr.decode(errors="replace")[:500],
                )
                shutil.rmtree(tmpdir, ignore_errors=True)
                return None
        except (TimeoutError, OSError) as exc:
            _logger.warning("soffice conversion failed for %s: %s", path.name, exc)
            shutil.rmtree(tmpdir, ignore_errors=True)
            return None

        converted_files = list(tmpdir.glob(f"*{self._target_ext}"))
        if not converted_files:
            _logger.warning("soffice produced no output for %s", path.name)
            shutil.rmtree(tmpdir, ignore_errors=True)
            return None

        return converted_files[0]

    @property
    def supported_extensions(self) -> list[str]:
        src_ext = next((k for k, v in _LEGACY_TO_MODERN.items() if v == self._target_ext), "")
        return [src_ext] if src_ext else []


# ====================== Parser Registry ======================

_PARSERS: dict[str, FileParser] | None = None


def _parsers() -> dict[str, FileParser]:
    """Build the parser registry on first use so importing the package stays light."""
    global _PARSERS
    if _PARSERS is None:
        from myrm_agent_harness.toolkits.file_parsers.container_xml_parser import EpubParser, OdfParser
        from myrm_agent_harness.toolkits.file_parsers.csv_parser import CsvParser
        from myrm_agent_harness.toolkits.file_parsers.docx import DocxParser
        from myrm_agent_harness.toolkits.file_parsers.excel import ExcelParser
        from myrm_agent_harness.toolkits.file_parsers.ipynb import IpynbParser
        from myrm_agent_harness.toolkits.file_parsers.ocr import OCRParser
        from myrm_agent_harness.toolkits.file_parsers.pdf.pdf_smart import SmartPDFParser
        from myrm_agent_harness.toolkits.file_parsers.pptx import PptxParser
        from myrm_agent_harness.toolkits.file_parsers.rtf_parser import RtfParser
        from myrm_agent_harness.toolkits.file_parsers.text import TextParser

        ocr_parser = OCRParser()
        _PARSERS = {
            ".txt": TextParser(),
            ".md": TextParser(),
            ".markdown": TextParser(),
            ".rst": TextParser(),
            ".text": TextParser(),
            ".json": TextParser(),
            ".jsonl": TextParser(),
            ".yaml": TextParser(),
            ".yml": TextParser(),
            ".xml": TextParser(),
            ".html": TextParser(),
            ".htm": TextParser(),
            ".pdf": SmartPDFParser(),
            ".docx": DocxParser(),
            ".doc": LegacyFormatParser(".docx", DocxParser()),
            ".xlsx": ExcelParser(),
            ".xls": LegacyFormatParser(".xlsx", ExcelParser()),
            ".pptx": PptxParser(),
            ".ppt": LegacyFormatParser(".pptx", PptxParser()),
            ".ipynb": IpynbParser(),
            ".png": ocr_parser,
            ".jpg": ocr_parser,
            ".jpeg": ocr_parser,
            ".tiff": ocr_parser,
            ".tif": ocr_parser,
            ".bmp": ocr_parser,
            ".webp": ocr_parser,
            ".csv": CsvParser(),
            ".rtf": RtfParser(),
            ".epub": EpubParser(),
            ".odt": OdfParser(".odt"),
            ".ods": OdfParser(".ods"),
            ".odp": OdfParser(".odp"),
        }
    return _PARSERS


# ====================== Factory Functions ======================


def _resolve_parser_extension(file_path: str) -> str:
    from myrm_agent_harness.toolkits.file_parsers.content_format_sniff import sniff_content_format

    path = Path(file_path)
    declared = path.suffix.lower()
    sniffed = sniff_content_format(path)
    if sniffed is None:
        return declared
    parsers = _parsers()
    if declared not in parsers:
        return sniffed
    if sniffed != declared:
        return sniffed
    return declared


def get_parser(file_path: str) -> FileParser:
    """Get parser for file based on extension with content sniff fallback."""
    ext = _resolve_parser_extension(file_path)
    parsers = _parsers()
    parser = parsers.get(ext)

    if parser is None:
        supported = ", ".join(parsers.keys())
        raise ValueError(f"Unsupported file type: {ext}. Supported: {supported}")

    return parser


def get_file_type(file_path: str) -> str:
    """Get file type (extension without dot)"""
    return Path(file_path).suffix.lower().lstrip(".")


def is_supported(file_path: str) -> bool:
    """Check if file type is supported (extension or content sniff)."""
    from myrm_agent_harness.toolkits.file_parsers.content_format_sniff import sniff_content_format

    path = Path(file_path)
    declared = path.suffix.lower()
    parsers = _parsers()
    if declared in parsers:
        return True
    return sniff_content_format(path) in parsers


def supported_extensions() -> frozenset[str]:
    """The file extensions, lower case with the dot, that have a parser."""
    return frozenset(_parsers())
