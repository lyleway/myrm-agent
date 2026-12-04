"""Unit tests for font-based heading detection in PDF files."""

from unittest.mock import Mock, PropertyMock

from myrm_agent_harness.toolkits.file_parsers.pdf.pdf_font_heading import (
    DetectedHeading,
    FontHeadingCollector,
    FontHeadingConfig,
    _compute_heading_sizes,
    _deduplicate_headers,
    _page_headings,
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


class TestComputeHeadingSizes:
    """Test font size analysis and heading level computation."""

    def test_identifies_heading_sizes(self):
        """Body text at 10pt, headings at 14pt and 12pt."""
        body_chars = [_make_char("x", 10.0, i) for i in range(100)]
        h1_chars = [_make_char("H", 14.0, 200 + i) for i in range(5)]
        h2_chars = [_make_char("S", 12.0, 300 + i) for i in range(10)]

        page = _make_page(body_chars + h1_chars + h2_chars)
        pdf = Mock()
        pdf.pages = [page]

        cfg = FontHeadingConfig(min_delta=1.5, sample_interval=1)
        result = _compute_heading_sizes(pdf.pages, cfg)

        assert 14.0 in result
        assert 12.0 in result
        assert result[14.0] == 1  # Largest = level 1
        assert result[12.0] == 2  # Smaller = level 2

    def test_no_headings_when_uniform_font(self):
        """All text at same size returns empty."""
        chars = [_make_char("x", 10.0, i) for i in range(50)]
        page = _make_page(chars)
        pdf = Mock()
        pdf.pages = [page]

        cfg = FontHeadingConfig(sample_interval=1)
        result = _compute_heading_sizes(pdf.pages, cfg)
        assert result == {}

    def test_respects_max_levels(self):
        """Limits detected levels to max_levels."""
        body_chars = [_make_char("x", 10.0, i) for i in range(100)]
        sizes = [18.0, 16.0, 14.0, 12.0, 11.5]
        extra_chars = []
        for s in sizes:
            extra_chars.extend([_make_char("H", s, 500 + i) for i in range(3)])

        page = _make_page(body_chars + extra_chars)
        pdf = Mock()
        pdf.pages = [page]

        cfg = FontHeadingConfig(min_delta=1.0, max_levels=3, sample_interval=1)
        result = _compute_heading_sizes(pdf.pages, cfg)

        assert len(result) <= 3

    def test_empty_pdf(self):
        """Empty PDF returns empty."""
        pdf = Mock()
        pdf.pages = []

        cfg = FontHeadingConfig(sample_interval=1)
        result = _compute_heading_sizes(pdf.pages, cfg)
        assert result == {}


class TestExtractHeadingText:
    """Test heading text extraction from pages."""

    def test_extracts_heading_text(self):
        """Extracts text matching heading sizes."""
        chars = [
            _make_char("T", 14.0, 10.0, 0.0),
            _make_char("i", 14.0, 10.0, 5.0),
            _make_char("t", 14.0, 10.0, 10.0),
            _make_char("l", 14.0, 10.0, 15.0),
            _make_char("e", 14.0, 10.0, 20.0),
            _make_char("b", 10.0, 30.0, 0.0),
            _make_char("o", 10.0, 30.0, 5.0),
            _make_char("d", 10.0, 30.0, 10.0),
            _make_char("y", 10.0, 30.0, 15.0),
        ]
        page = _make_page(chars, page_number=1)
        size_to_level = {14.0: 1}
        cfg = FontHeadingConfig()
        result = _page_headings(page, size_to_level, cfg)

        assert len(result) == 1
        assert result[0].title == "Title"
        assert result[0].level == 1
        assert result[0].page_num == 1

    def test_filters_short_titles(self):
        """Titles shorter than min_title_length are excluded."""
        chars = [_make_char("A", 14.0, 10.0)]
        page = _make_page(chars, page_number=1)
        size_to_level = {14.0: 1}
        cfg = FontHeadingConfig(min_title_length=2)
        result = _page_headings(page, size_to_level, cfg)

        assert len(result) == 0

    def test_filters_numeric_only_titles(self):
        """Digit-only titles (page numbers) are excluded."""
        chars = [
            _make_char("1", 14.0, 10.0, 0.0),
            _make_char("2", 14.0, 10.0, 5.0),
            _make_char("3", 14.0, 10.0, 10.0),
        ]
        page = _make_page(chars, page_number=1)
        size_to_level = {14.0: 1}
        cfg = FontHeadingConfig()
        result = _page_headings(page, size_to_level, cfg)

        assert len(result) == 0

    def test_multi_line_headings_split_correctly(self):
        """Lines at different vertical positions become separate headings."""
        chars = [
            _make_char("A", 14.0, 10.0, 0.0),
            _make_char("B", 14.0, 10.0, 5.0),
            _make_char("C", 14.0, 50.0, 0.0),
            _make_char("D", 14.0, 50.0, 5.0),
        ]
        page = _make_page(chars, page_number=1)
        size_to_level = {14.0: 1}
        cfg = FontHeadingConfig()
        result = _page_headings(page, size_to_level, cfg)

        assert len(result) == 2
        assert result[0].title == "AB"
        assert result[1].title == "CD"

    def test_filters_too_long_titles(self):
        """Titles exceeding max_title_length are excluded."""
        long_text = "A" * 130
        chars = [_make_char(c, 14.0, 10.0, i * 5.0) for i, c in enumerate(long_text)]
        page = _make_page(chars, page_number=1)
        size_to_level = {14.0: 1}
        cfg = FontHeadingConfig(max_title_length=120)
        result = _page_headings(page, size_to_level, cfg)

        assert len(result) == 0

    def test_filters_noise_pattern_titles(self):
        """Titles matching noise pattern (dots, dashes) are excluded."""
        noise = "1.2.3..."
        chars = [_make_char(c, 14.0, 10.0, i * 5.0) for i, c in enumerate(noise)]
        page = _make_page(chars, page_number=1)
        size_to_level = {14.0: 1}
        cfg = FontHeadingConfig()
        result = _page_headings(page, size_to_level, cfg)

        assert len(result) == 0

    def test_handles_size_not_in_level_map(self):
        """Characters whose rounded size is not in size_to_level are skipped."""
        chars = [
            _make_char("H", 14.0, 10.0, 0.0),
            _make_char("i", 14.0, 10.0, 5.0),
        ]
        page = _make_page(chars, page_number=1)
        size_to_level = {16.0: 1}
        cfg = FontHeadingConfig()
        result = _page_headings(page, size_to_level, cfg)

        assert len(result) == 0


class TestDeduplicateHeaders:
    """Test page header/footer deduplication."""

    def test_removes_repeated_text(self):
        """Text appearing on >30% of pages is filtered."""
        headings = [
            DetectedHeading(level=1, title="Chapter 1", page_num=1),
            DetectedHeading(level=1, title="My Document", page_num=1),
            DetectedHeading(level=1, title="My Document", page_num=2),
            DetectedHeading(level=1, title="My Document", page_num=3),
            DetectedHeading(level=1, title="My Document", page_num=4),
        ]

        result = _deduplicate_headers(headings, total_pages=10, threshold=0.3)

        titles = [h.title for h in result]
        assert "Chapter 1" in titles
        assert "My Document" not in titles

    def test_keeps_infrequent_text(self):
        """Text appearing on <=30% of pages is kept."""
        headings = [
            DetectedHeading(level=1, title="Section A", page_num=1),
            DetectedHeading(level=1, title="Section B", page_num=3),
            DetectedHeading(level=1, title="Section C", page_num=5),
        ]

        result = _deduplicate_headers(headings, total_pages=10, threshold=0.3)
        assert len(result) == 3


class TestFontHeadingCollector:
    """The detection pipeline end to end: sample, feed every page, read the headings."""

    def test_full_pipeline(self):
        """End-to-end test with mock PDF (realistic ratio: many body chars, few heading chars)."""
        body_chars = [_make_char("x", 10.0, 100.0 + i * 2, i) for i in range(200)]
        heading_chars = [
            _make_char("I", 14.0, 10.0, 0.0),
            _make_char("n", 14.0, 10.0, 5.0),
            _make_char("t", 14.0, 10.0, 10.0),
            _make_char("r", 14.0, 10.0, 15.0),
            _make_char("o", 14.0, 10.0, 20.0),
        ]

        page = _make_page(heading_chars + body_chars, page_number=1)
        pdf = Mock()
        pdf.pages = [page]

        result = _detect(pdf.pages, FontHeadingConfig(sample_interval=1))

        assert len(result) >= 1
        assert result[0].title == "Intro"
        assert result[0].level == 1
        assert result[0].page_num == 1

    def test_returns_empty_for_no_headings(self):
        """PDF with uniform font returns empty list."""
        chars = [_make_char("x", 10.0, i) for i in range(50)]
        page = _make_page(chars, page_number=1)
        pdf = Mock()
        pdf.pages = [page]

        result = _detect(pdf.pages, FontHeadingConfig(sample_interval=1))
        assert result == []

    def test_sampling_failure_returns_no_headings(self):
        """A page that cannot be read while sampling ends the detection, not the parse."""
        page = Mock()
        type(page).chars = PropertyMock(side_effect=RuntimeError("corrupt"))
        page.page_number = 1

        assert _detect([page]) == []

    def test_feed_failure_discards_the_headings_found_so_far(self):
        """Headings are all-or-nothing: a page that fails while read leaves no half-detected outline."""
        body_chars = [_make_char("x", 10.0, 100.0 + i, i) for i in range(200)]
        good = _make_page([_make_char(c, 14.0, 10.0, j * 5.0) for j, c in enumerate("Intro")] + body_chars, 1)
        bad = Mock()
        bad.page_number = 2
        type(bad).chars = PropertyMock(side_effect=[body_chars, RuntimeError("corrupt")])

        assert _detect([good, bad], FontHeadingConfig(sample_interval=1)) == []
