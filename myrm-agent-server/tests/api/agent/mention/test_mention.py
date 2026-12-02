"""Tests for app.services.agent.params.mention.

Tests _build_mention_reference_context, _inject_mentioned_files_into_query,
_parse_document, and _format_size with real file I/O.
"""

from __future__ import annotations

import os
import tempfile

import pytest

from app.services.agent.params.models import MentionReferenceRequest


def _file_references(*paths: str) -> list[MentionReferenceRequest]:
    """The structured references the page sends for workspace files picked by path."""
    return [MentionReferenceRequest(type="workspace_file", path=path, label=path) for path in paths]


class TestBuildMentionReferenceContext:
    """Tests for _build_mention_reference_context."""

    def _make_workspace(self, files: dict[str, str | bytes]) -> str:
        """Create a temporary workspace with given files."""
        tmpdir = tempfile.mkdtemp()
        for rel_path, content in files.items():
            abs_path = os.path.join(tmpdir, rel_path)
            os.makedirs(os.path.dirname(abs_path), exist_ok=True)
            mode = "wb" if isinstance(content, bytes) else "w"
            with open(abs_path, mode) as f:
                f.write(content)
        return tmpdir

    @pytest.mark.asyncio
    async def test_inline_small_text_file(self) -> None:
        from app.services.agent.params.mention import _build_mention_reference_context

        workspace = self._make_workspace({"notes.txt": "Hello World"})
        result, warnings, tokens = await _build_mention_reference_context(_file_references("notes.txt"), workspace)

        assert "<mentioned_files>" in result
        assert 'path="notes.txt"' in result
        assert 'type="text"' in result
        assert "Hello World" in result
        assert isinstance(warnings, list)
        assert isinstance(tokens, int)

    @pytest.mark.asyncio
    async def test_file_not_found(self) -> None:
        from app.services.agent.params.mention import _build_mention_reference_context

        workspace = self._make_workspace({})
        result, warnings, tokens = await _build_mention_reference_context(_file_references("missing.txt"), workspace)

        assert 'error="file not found"' in result

    @pytest.mark.asyncio
    async def test_directory_not_treated_as_file(self) -> None:
        from app.services.agent.params.mention import _build_mention_reference_context

        workspace = self._make_workspace({"subdir/dummy.txt": "x"})
        result, warnings, tokens = await _build_mention_reference_context(_file_references("subdir"), workspace)

        assert 'error="file not found"' in result

    @pytest.mark.asyncio
    async def test_path_outside_workspace(self) -> None:
        from app.services.agent.params.mention import _build_mention_reference_context

        workspace = self._make_workspace({})
        result, warnings, tokens = await _build_mention_reference_context(_file_references("../../etc/passwd"), workspace)

        assert 'error="path outside workspace"' in result

    @pytest.mark.asyncio
    async def test_binary_file_metadata_only(self) -> None:
        from app.services.agent.params.mention import _build_mention_reference_context

        workspace = self._make_workspace({"image.png": b"\x89PNG\r\n\x1a\n" + b"\x00" * 100})
        result, warnings, tokens = await _build_mention_reference_context(_file_references("image.png"), workspace)

        assert 'type="binary"' in result
        assert "use file_read_tool" in result

    @pytest.mark.asyncio
    async def test_pdf_binary_metadata_only(self) -> None:
        from app.services.agent.params.mention import _build_mention_reference_context

        workspace = self._make_workspace({"doc.pdf": b"%PDF-1.4 fake content"})
        result, warnings, tokens = await _build_mention_reference_context(_file_references("doc.pdf"), workspace)

        assert 'type="binary"' in result

    @pytest.mark.asyncio
    async def test_max_files_limit(self) -> None:
        from app.services.agent.params.mention import _MENTION_MAX_FILES, _build_mention_reference_context

        files: dict[str, str | bytes] = {f"file_{i}.txt": f"content {i}" for i in range(15)}
        workspace = self._make_workspace(files)
        paths = [f"file_{i}.txt" for i in range(15)]
        result, warnings, tokens = await _build_mention_reference_context(_file_references(*paths), workspace)

        assert result.count("mentioned_file") <= _MENTION_MAX_FILES * 2 + 2

    @pytest.mark.asyncio
    async def test_large_text_file_not_inlined(self) -> None:
        from app.services.agent.params.mention import _build_mention_reference_context

        big_content = "x" * (150 * 1024)
        workspace = self._make_workspace({"big.txt": big_content})
        result, warnings, tokens = await _build_mention_reference_context(_file_references("big.txt"), workspace)

        assert "Content too large to inline" in result

    @pytest.mark.asyncio
    async def test_multiple_files(self) -> None:
        from app.services.agent.params.mention import _build_mention_reference_context

        workspace = self._make_workspace(
            {
                "a.txt": "Alpha",
                "b.md": "Beta",
            }
        )
        result, warnings, tokens = await _build_mention_reference_context(_file_references("a.txt", "b.md"), workspace)

        assert "Alpha" in result
        assert "Beta" in result

    @pytest.mark.asyncio
    async def test_empty_list_returns_empty(self) -> None:
        from app.services.agent.params.mention import _build_mention_reference_context

        workspace = self._make_workspace({})
        result, warnings, tokens = await _build_mention_reference_context([], workspace)

        assert result == ""

    @pytest.mark.asyncio
    async def test_docx_document_parsed(self) -> None:
        Document = pytest.importorskip("docx", reason="python-docx not installed").Document

        from app.services.agent.params.mention import _build_mention_reference_context

        workspace = tempfile.mkdtemp()
        docx_path = os.path.join(workspace, "report.docx")
        doc = Document()
        doc.add_heading("Quarterly Report", level=1)
        doc.add_paragraph("Revenue increased 25%.")
        doc.save(docx_path)

        result, warnings, tokens = await _build_mention_reference_context(_file_references("report.docx"), workspace)

        assert 'type="document"' in result
        assert "Quarterly Report" in result
        assert "Revenue increased 25%" in result

    @pytest.mark.asyncio
    async def test_xlsx_document_parsed(self) -> None:
        Workbook = pytest.importorskip("openpyxl", reason="openpyxl not installed").Workbook

        from app.services.agent.params.mention import _build_mention_reference_context

        workspace = tempfile.mkdtemp()
        xlsx_path = os.path.join(workspace, "data.xlsx")
        wb = Workbook()
        ws = wb.active
        assert ws is not None
        ws.append(["Name", "Score"])
        ws.append(["Alice", 95])
        wb.save(xlsx_path)

        result, warnings, tokens = await _build_mention_reference_context(_file_references("data.xlsx"), workspace)

        assert 'type="document"' in result
        assert "Alice" in result

    @pytest.mark.asyncio
    async def test_pptx_document_parsed(self) -> None:
        Presentation = pytest.importorskip("pptx", reason="python-pptx not installed").Presentation

        from app.services.agent.params.mention import _build_mention_reference_context

        workspace = tempfile.mkdtemp()
        pptx_path = os.path.join(workspace, "slides.pptx")
        prs = Presentation()
        slide = prs.slides.add_slide(prs.slide_layouts[0])
        slide.shapes.title.text = "Strategic Plan"
        slide.placeholders[1].text = "Key initiatives"
        prs.save(pptx_path)

        result, warnings, tokens = await _build_mention_reference_context(_file_references("slides.pptx"), workspace)

        assert 'type="document"' in result
        assert "Strategic Plan" in result
        assert "Key initiatives" in result


class TestInjectMentionedFilesIntoQuery:
    """Tests for _inject_mentioned_files_into_query."""

    def test_string_query(self) -> None:
        from app.services.agent.params.mention import _inject_mentioned_files_into_query

        result = _inject_mentioned_files_into_query("Hello", "<ctx>files</ctx>")
        assert result == "Hello<ctx>files</ctx>"

    def test_empty_context_noop(self) -> None:
        from app.services.agent.params.mention import _inject_mentioned_files_into_query

        result = _inject_mentioned_files_into_query("Hello", "")
        assert result == "Hello"

    def test_multimodal_query_with_text(self) -> None:
        from app.services.agent.params.mention import _inject_mentioned_files_into_query

        query: list[dict[str, object]] = [{"type": "text", "text": "Analyze this"}]
        result = _inject_mentioned_files_into_query(query, "<ctx>data</ctx>")

        assert isinstance(result, list)
        text = result[0]["text"]
        assert isinstance(text, str)
        assert "Analyze this<ctx>data</ctx>" in text

    def test_multimodal_query_no_text_part(self) -> None:
        from app.services.agent.params.mention import _inject_mentioned_files_into_query

        query: list[dict[str, object]] = [{"type": "image_url", "url": "http://example.com/img.png"}]
        result = _inject_mentioned_files_into_query(query, "<ctx>data</ctx>")

        assert isinstance(result, list)
        assert len(result) == 2
        assert result[1]["type"] == "text"


class TestParseDocument:
    """Tests for _parse_document."""

    def test_docx_parse(self) -> None:
        Document = pytest.importorskip("docx", reason="python-docx not installed").Document

        from app.services.agent.params.mention import _parse_document

        with tempfile.NamedTemporaryFile(suffix=".docx", delete=False) as f:
            doc = Document()
            doc.add_paragraph("Test paragraph")
            doc.save(f.name)
            result = _parse_document(f.name, ".docx")
            os.unlink(f.name)

        assert result is not None
        assert "Test paragraph" in result

    def test_xlsx_parse(self) -> None:
        Workbook = pytest.importorskip("openpyxl", reason="openpyxl not installed").Workbook

        from app.services.agent.params.mention import _parse_document

        with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False) as f:
            wb = Workbook()
            ws = wb.active
            assert ws is not None
            ws.append(["Col1", "Col2"])
            wb.save(f.name)
            result = _parse_document(f.name, ".xlsx")
            os.unlink(f.name)

        assert result is not None
        assert "Col1" in result

    def test_pptx_parse(self) -> None:
        Presentation = pytest.importorskip("pptx", reason="python-pptx not installed").Presentation

        from app.services.agent.params.mention import _parse_document

        with tempfile.NamedTemporaryFile(suffix=".pptx", delete=False) as f:
            prs = Presentation()
            slide = prs.slides.add_slide(prs.slide_layouts[0])
            slide.shapes.title.text = "Test Slide"
            prs.save(f.name)
            result = _parse_document(f.name, ".pptx")
            os.unlink(f.name)

        assert result is not None
        assert "Test Slide" in result

    def test_unsupported_extension(self) -> None:
        from app.services.agent.params.mention import _parse_document

        result = _parse_document("/tmp/fake.odt", ".odt")
        assert result is None


class TestFormatSize:
    """Tests for _format_size."""

    def test_bytes(self) -> None:
        from app.services.agent.params.mention import _format_size

        assert _format_size(500) == "500B"

    def test_kilobytes(self) -> None:
        from app.services.agent.params.mention import _format_size

        assert _format_size(2048) == "2.0KB"

    def test_megabytes(self) -> None:
        from app.services.agent.params.mention import _format_size

        assert _format_size(5 * 1024 * 1024) == "5.0MB"


def _build_minimal_pdf_bytes(text: str) -> bytes:
    """Build a minimal valid PDF 1.4 with a single text page."""
    stream_content = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET"
    stream_bytes = stream_content.encode("latin-1")
    stream_len = len(stream_bytes)

    objects = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>\nendobj\n",
        f"4 0 obj\n<< /Length {stream_len} >>\nstream\n".encode("latin-1") + stream_bytes + b"\nendstream\nendobj\n",
        b"5 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
    ]

    body = b""
    offsets: list[int] = []
    header = b"%PDF-1.4\n"
    pos = len(header)

    for obj in objects:
        offsets.append(pos)
        body += obj
        pos += len(obj)

    xref_pos = pos
    xref = f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n"
    for offset in offsets:
        xref += f"{offset:010d} 00000 n \n"

    trailer = f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n"
    return header + body + xref.encode("latin-1") + trailer.encode("latin-1")


class TestParseStoredDocument:
    """Tests for _parse_stored_document (stored-file PDF path via SmartPDFParser)."""

    @pytest.mark.asyncio
    async def test_parses_real_pdf_text(self) -> None:
        from app.services.agent.params.mention import _parse_stored_document

        pdf_bytes = _build_minimal_pdf_bytes("Stored contract terms")
        result = await _parse_stored_document(pdf_bytes, ".pdf", "contract.pdf")

        assert result is not None
        assert "Stored contract terms" in result

    @pytest.mark.asyncio
    async def test_invalid_pdf_returns_none(self) -> None:
        from app.services.agent.params.mention import _parse_stored_document

        result = await _parse_stored_document(b"%PDF-1.4 fake content", ".pdf", "bad.pdf")

        assert result is None
