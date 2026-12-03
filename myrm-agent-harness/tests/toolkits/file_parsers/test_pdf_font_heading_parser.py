"""Font heading detection as the PDF parser runs it: the heading_detection modes and the headings of multi-page files."""

from unittest.mock import Mock

import pytest

from myrm_agent_harness.toolkits.file_parsers.pdf.pdf_font_heading import (
    DetectedHeading,
    FontHeadingCollector,
    FontHeadingConfig,
)


def _make_char(text: str, size: float, top: float, x0: float = 0.0) -> dict:
    """Helper to create a mock character dict."""
    return {"text": text, "size": size, "top": top, "x0": x0}


def _make_page(chars: list[dict], page_number: int = 1) -> Mock:
    """Helper to create a mock pdfplumber page."""
    page = Mock()
    page.chars = chars
    page.page_number = page_number
    return page


def _detect(pages: list, config: FontHeadingConfig | None = None) -> list[DetectedHeading]:
    """Run the collector the way the parser does: sample the slice, feed each page, read the headings."""
    collector = FontHeadingCollector(pages, config)
    for page in pages:
        collector.feed(page)
    return collector.headings()


class TestPDFPlumberParserIntegration:
    """Test heading_detection parameter integration in PDFPlumberParser."""

    def test_heading_detection_parameter_accepted(self):
        """Parser accepts heading_detection parameter."""
        from myrm_agent_harness.toolkits.file_parsers.pdf import PDFPlumberParser

        parser = PDFPlumberParser(heading_detection="auto")
        assert parser._heading_detection == "auto"

        parser = PDFPlumberParser(heading_detection="bookmarks")
        assert parser._heading_detection == "bookmarks"

        parser = PDFPlumberParser(heading_detection="font")
        assert parser._heading_detection == "font"

    @pytest.mark.parametrize("mode", ["auto", "font"])
    def test_font_heading_fallback_in_parse_sync(self, mode, tmp_path):
        """When no bookmarks exist, parse_sync falls back to font heading detection."""
        from unittest.mock import patch

        from myrm_agent_harness.toolkits.file_parsers.pdf import PDFPlumberParser

        parser = PDFPlumberParser(heading_detection=mode, extract_tables=False, extract_bookmarks=True)
        test_pdf = tmp_path / "test.pdf"
        test_pdf.write_text("dummy")

        body_chars = [_make_char("x", 10.0, 100.0 + i, i) for i in range(100)]
        heading_chars = [
            _make_char("T", 14.0, 10.0, 0.0),
            _make_char("e", 14.0, 10.0, 5.0),
            _make_char("s", 14.0, 10.0, 10.0),
            _make_char("t", 14.0, 10.0, 15.0),
        ]

        mock_page = Mock()
        mock_page.chars = heading_chars + body_chars
        mock_page.page_number = 1
        mock_page.extract_text = Mock(return_value="body text content")
        mock_page.extract_tables = Mock(return_value=[])
        mock_page.page_obj = Mock()
        mock_page.page_obj.pageid = 100

        mock_pdf = Mock()
        mock_pdf.pages = [mock_page]
        mock_pdf.doc = Mock()
        mock_pdf.doc.get_outlines = Mock(return_value=[])

        with patch("pdfplumber.open") as mock_open:
            mock_open.return_value.__enter__ = Mock(return_value=mock_pdf)
            mock_open.return_value.__exit__ = Mock(return_value=False)

            result = parser.parse_sync(str(test_pdf))

        assert "# Test" in result.text

    def test_bookmarks_mode_skips_font_detection(self, tmp_path):
        """When heading_detection='bookmarks', font detection is never called."""
        from unittest.mock import patch

        from myrm_agent_harness.toolkits.file_parsers.pdf import PDFPlumberParser

        parser = PDFPlumberParser(heading_detection="bookmarks", extract_tables=False, extract_bookmarks=True)
        test_pdf = tmp_path / "test.pdf"
        test_pdf.write_text("dummy")

        mock_page = Mock()
        mock_page.chars = [_make_char("x", 10.0, i) for i in range(50)]
        mock_page.page_number = 1
        mock_page.extract_text = Mock(return_value="content")
        mock_page.extract_tables = Mock(return_value=[])
        mock_page.page_obj = Mock()
        mock_page.page_obj.pageid = 100

        mock_pdf = Mock()
        mock_pdf.pages = [mock_page]
        mock_pdf.doc = Mock()
        mock_pdf.doc.get_outlines = Mock(return_value=[])

        with (
            patch("pdfplumber.open") as mock_open,
            patch("myrm_agent_harness.toolkits.file_parsers.pdf.pdf.FontHeadingCollector") as mock_collector,
        ):
            mock_open.return_value.__enter__ = Mock(return_value=mock_pdf)
            mock_open.return_value.__exit__ = Mock(return_value=False)

            parser.parse_sync(str(test_pdf))

        mock_collector.assert_not_called()

    def test_multi_page_font_heading_cross_pages(self, tmp_path):
        """Font heading detection works across multiple pages."""
        from unittest.mock import patch

        from myrm_agent_harness.toolkits.file_parsers.pdf import PDFPlumberParser

        parser = PDFPlumberParser(heading_detection="auto", extract_tables=False, extract_bookmarks=True)
        test_pdf = tmp_path / "test.pdf"
        test_pdf.write_text("dummy")

        def make_page_with_heading(heading_text: str, page_num: int) -> Mock:
            body = [_make_char("x", 10.0, 50.0 + i, i) for i in range(80)]
            h_chars = [_make_char(c, 14.0, 10.0, j * 5.0) for j, c in enumerate(heading_text)]
            page = Mock()
            page.chars = h_chars + body
            page.page_number = page_num
            page.extract_text = Mock(return_value=f"Body text page {page_num}")
            page.extract_tables = Mock(return_value=[])
            page.page_obj = Mock()
            page.page_obj.pageid = 100 + page_num
            return page

        pages = [
            make_page_with_heading("Introduction", 1),
            make_page_with_heading("Methods", 2),
            make_page_with_heading("Results", 3),
        ]

        mock_pdf = Mock()
        mock_pdf.pages = pages
        mock_pdf.doc = Mock()
        mock_pdf.doc.get_outlines = Mock(return_value=[])

        with patch("pdfplumber.open") as mock_open:
            mock_open.return_value.__enter__ = Mock(return_value=mock_pdf)
            mock_open.return_value.__exit__ = Mock(return_value=False)
            result = parser.parse_sync(str(test_pdf))

        assert "# Introduction" in result.text
        assert "# Methods" in result.text
        assert "# Results" in result.text

    def test_bookmarks_present_suppresses_font_detection(self, tmp_path):
        """When bookmarks are successfully extracted, font detection is not triggered."""
        from unittest.mock import patch

        from myrm_agent_harness.toolkits.file_parsers.pdf import PDFPlumberParser

        parser = PDFPlumberParser(heading_detection="auto", extract_tables=False, extract_bookmarks=True)
        test_pdf = tmp_path / "test.pdf"
        test_pdf.write_text("dummy")

        mock_page = Mock()
        mock_page.chars = [_make_char("x", 10.0, i) for i in range(50)]
        mock_page.page_number = 1
        mock_page.extract_text = Mock(return_value="content")
        mock_page.extract_tables = Mock(return_value=[])
        mock_page.page_obj = Mock()
        mock_page.page_obj.pageid = 100

        mock_pdf = Mock()
        mock_pdf.pages = [mock_page]
        mock_pdf.doc = Mock()
        mock_pdf.doc.get_outlines = Mock(return_value=[(1, "Chapter 1", [Mock(objid=100)], None, None)])

        with (
            patch("pdfplumber.open") as mock_open,
            patch("myrm_agent_harness.toolkits.file_parsers.pdf.pdf.FontHeadingCollector") as mock_collector,
        ):
            mock_open.return_value.__enter__ = Mock(return_value=mock_pdf)
            mock_open.return_value.__exit__ = Mock(return_value=False)
            result = parser.parse_sync(str(test_pdf))

        mock_collector.assert_not_called()
        assert "# Chapter 1" in result.text

    def test_multi_page_sequential_with_font_heading(self, tmp_path):
        """Font heading detection works together with sequential multi-page parsing."""
        from unittest.mock import patch

        from myrm_agent_harness.toolkits.file_parsers.pdf import PDFPlumberParser

        parser = PDFPlumberParser(
            heading_detection="auto",
            extract_tables=False,
            extract_bookmarks=True,
        )
        test_pdf = tmp_path / "test.pdf"
        test_pdf.write_text("dummy")

        pages = []
        for i in range(12):
            body = [_make_char("x", 10.0, 50.0 + j, j) for j in range(60)]
            h_chars = [_make_char(c, 14.0, 10.0, j * 5.0) for j, c in enumerate(f"Sec{i}")]
            page = Mock()
            page.chars = h_chars + body
            page.page_number = i + 1
            page.extract_text = Mock(return_value=f"page {i + 1}")
            page.extract_tables = Mock(return_value=[])
            page.page_obj = Mock()
            page.page_obj.pageid = 100 + i
            pages.append(page)

        mock_pdf = Mock()
        mock_pdf.pages = pages
        mock_pdf.doc = Mock()
        mock_pdf.doc.get_outlines = Mock(return_value=[])

        with patch("pdfplumber.open") as mock_open:
            mock_open.return_value.__enter__ = Mock(return_value=mock_pdf)
            mock_open.return_value.__exit__ = Mock(return_value=False)
            result = parser.parse_sync(str(test_pdf))

        assert result.metadata["page_count"] == 12
        assert "# Sec0" in result.text
        assert "# Sec11" in result.text

    def test_dedup_filters_headers_in_multi_page(self):
        """Headers appearing on many pages (like page footers) are filtered out."""
        body_chars = [_make_char("x", 10.0, 50.0 + i, i) for i in range(100)]

        pages = []
        for i in range(10):
            h_chars = [_make_char(c, 14.0, 10.0, j * 5.0) for j, c in enumerate("Footer Text")]
            unique_h = [_make_char(c, 14.0, 30.0, j * 5.0) for j, c in enumerate(f"Chapter {i}")]
            page = _make_page(h_chars + unique_h + body_chars, page_number=i + 1)
            pages.append(page)

        pdf = Mock()
        pdf.pages = pages

        result = _detect(pdf.pages, FontHeadingConfig(sample_interval=1))

        titles = [h.title for h in result]
        assert "Footer Text" not in titles
        assert any(t.startswith("Chapter") for t in titles)

    def test_custom_config_integration(self):
        """Custom FontHeadingConfig parameters are respected."""
        body_chars = [_make_char("x", 10.0, 100.0 + i, i) for i in range(200)]
        heading_chars = [_make_char(c, 11.0, 10.0, j * 5.0) for j, c in enumerate("SmallH")]

        page = _make_page(heading_chars + body_chars, page_number=1)
        pdf = Mock()
        pdf.pages = [page]

        strict_config = FontHeadingConfig(min_delta=3.0, sample_interval=1)
        result = _detect(pdf.pages, strict_config)
        assert len(result) == 0

        loose_config = FontHeadingConfig(min_delta=0.5, sample_interval=1)
        result = _detect(pdf.pages, loose_config)
        assert len(result) >= 1

    def test_get_parser_returns_smart_pdf_parser(self):
        """Default parser from get_parser is SmartPDFParser (text + OCR fallback)."""
        from myrm_agent_harness.toolkits.file_parsers import SmartPDFParser, get_parser

        parser = get_parser("document.pdf")
        assert isinstance(parser, SmartPDFParser)
        assert parser.supported_extensions == [".pdf"]
