# file_parsers/

## Overview
File parsers toolkit. Aggregates parsers for PDF, Word, Excel, PowerPoint, text,
Jupyter Notebook, images (OCR), and legacy OLE2 formats (.doc/.xls/.ppt via soffice
auto-conversion).

## File & Submodule Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| __init__.py | Package | File parsers toolkit entry point. Aggregates parsers, LegacyFormatParser (OLE2 magic detection + soffice conversion for .doc/.xls/.ppt), and factory functions (`get_parser`, `get_file_type`, `is_supported`, and `supported_extensions` for callers that judge a name on its text without touching the filesystem). | ✅ |
| archive_budget.py | Core | Unpacking budget for ZIP containers: `check_zip_budget` inflates every member through the standard-library reader and counts the bytes that come out, because the sizes in an archive's headers are its author's word and deflate shrinks a run of zeros about a thousand to one; it refuses a container that inflates past `UNPACKED_BUDGET_BYTES` (32 MB), lists more than `MAX_ARCHIVE_MEMBERS` (4,096) entries, or holds a member that is neither stored nor deflated (the bzip2 and LZMA readers return a whole block at once, so reading them in steps would still fill memory); a member the reader cannot read counts only what it produced, and a file that is not a ZIP is left alone. Mechanism only: the caller decides which files to check (`web_fetch/processing/binary_router.py` does it for every body that is a ZIP container) | ✅ |
| base.py | Core | File parser base classes and data structures (PDFHeading/PDFTable/PDFParseResult) | ✅ |
| content_format_sniff.py | Core | Content sniffing: detect file format from a file path or bytes (magic bytes) independent of extension; zip containers are named by `utils.content_sniff.zip_file_extension`, the same rules the web fetch tiers use | ✅ |
| container_xml_parser.py | Core | EPUB (XHTML items) and OpenDocument (`content.xml` of odt, ods, odp) text extraction; the archive is read and the XML parsed on a worker thread, and a chapter's tags are stripped by `utils.html_tags.strip_tags`, in time linear in its length, whatever the markup | ✅ |
| csv_parser.py | Core | CSV file parser with Markdown output; reads through `text_decoding.read_text_file` | ✅ |
| docx.py | Core | Word document parser. Supports markdown (headings, lists, tables with merged-cell dedup, document order, embedded image refs) and structure mode (JSON metadata with paragraph IDs, styles, table cell map with row/col coordinates for incremental edits and form filling). | ✅ |
| docx_embedded_assets.py | Core | DOCX OOXML relationship-id → image bytes extractor and markdown ref localizer into wiki assets | ✅ |
| docx_styles.py | Core | `ParagraphStyleNames`: the style name of a paragraph, resolved from a table built once per document. python-docx's `Paragraph.style` rescans every style on each call (94% of the parse time on a document of short paragraphs: 100,000 paragraphs 51.3 s, 2.8 s with the table, output byte-identical); `tests/toolkits/file_parsers/test_docx_styles.py` holds python-docx as the oracle and fails if either builder asks `Paragraph.style` again | ✅ |
| excel.py | Core | Excel file parser. Supports markdown/text (content), structure (JSON metadata for token-efficient overview), audit (formula error detection). Dynamic data_only based on mode. | ✅ |
| gfm_normalize.py | Core | Normalize parser output into consistent GitHub Flavored Markdown | ✅ |
| image_filter.py | Core | Smart image ablation filter. Intercepts UI noise, decorative lines, tiny logos, | ✅ |
| ocr.py | Core | OCR parser for images using RapidOCR (PP-OCR models on ONNX Runtime). Supports CJK languages natively. | ✅ |
| pdf/（子包） | Core | PDF 解析子域：pdfplumber 文本/表格解析编排、智能提取（Text/Hybrid/Image + OCR 兜底）、SmartPDFParser 适配器、书签/编号/字号多信号标题管线（含垃圾书签质量门与行内落位）、跨页表格保守缝合、无边框表格启发式提取。`pdf*` 模块聚合于此，`pdf/__init__.py` 为聚合门面统一 re-export | ✅ |
| pptx.py | Core | PowerPoint document parser. Supports markdown (slide text including text inside nested groups, tables, chart title and series values, picture alt text, speaker notes) and structure mode (JSON metadata with shape IDs, types, positions, layouts for incremental edits; group shapes list their children). Native Office Math equations and SmartArt text are not read. | ✅ |
| rtf_parser.py | Core | RTF parser with font/color group handling and Markdown output | ✅ |
| text.py | Core | Text file parser; reads through `text_decoding.read_text_file` | ✅ |
| text_decoding.py | Core | The one place where file bytes become text: UTF-8, UTF-16/32 with a byte-order mark, UTF-8 with a few damaged bytes, then GBK/GB18030, Big5, Shift-JIS, EUC-JP, EUC-KR and Windows-1252 identified with `charset-normalizer`. A legacy guess needs strong evidence and must decode the whole text; binary data and text that cannot be identified reliably raise `TextDecodingError` instead of becoming replacement-character garbage. `identify_legacy_encoding` names the legacy encoding of non-UTF-8 bytes for the web page decoder, which decodes an undeclared page with it. Shared by `TextParser`, `CsvParser`, the Wiki source loader, the server source-sync converter, the server Wiki folder, ZIP and Obsidian imports, and the web page decoder | ✅ |
| ipynb.py | Core | Jupyter Notebook parser. Extracts Markdown/code/raw cells, outputs plots (multimodal blocks), preserves cell tags, and applies 10K/100-line safe truncation. | ✅ |

## Dependencies

- **Core**: `pdfplumber`（含 pypdfium2 传递依赖；`pdf/pdf.py`, `pdf/pdf_content_extractor.py`, `file_read_tool`）
- **Core**: `charset-normalizer`（`text_decoding.py` 识别非 UTF-8 文本的编码，文件解析与网页正文共用；pdfminer-six、requests 亦依赖，不增加新的已安装包；版本范围 `>=3.5.2,<3.6`，识别结果随小版本变化，升级前重跑 `tests/toolkits/file_parsers/test_text_decoding.py` 与 `tests/toolkits/web_fetch/test_charset_and_pipeline_bypass.py`）
- **Optional `[file-parsers]`**: `python-docx`, `openpyxl`, `python-pptx`
- **Optional `[pdf-ocr]`**: `rapidocr` + `onnxruntime`（`ocr.py` 扫描 PDF OCR 兜底，经 `pdf/pdf_smart.py`/`extract_pdf_content` 接入；缺失时降级返回文本层/页面图）
- **Stdlib**: `json`（`ipynb.py`，无额外依赖）
