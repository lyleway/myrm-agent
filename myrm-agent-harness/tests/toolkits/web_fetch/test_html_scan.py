"""Linear-time HTML scans: the title and body results of the regexes they replace, the text the HTML parser reads
from a page stripped of script and style, and bounded cost on hostile pages."""

from __future__ import annotations

import random
import re

import pytest
from bs4 import BeautifulSoup

from myrm_agent_harness.toolkits.web_fetch.processing.antibot_detector import is_blocked
from myrm_agent_harness.toolkits.web_fetch.processing.html_scan import (
    body_content,
    extract_title,
    strip_script_and_style,
    strip_script_and_style_bytes,
)

# The regexes the title and body scans replace. They define the expected result for every input.
_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)
_BODY_RE = re.compile(r"<body\b[^>]*>([\s\S]*)</body>", re.IGNORECASE)

_PAGE_SIZE = 750_000


class TestExtractTitle:
    @pytest.mark.parametrize(
        ("html", "expected"),
        [
            ("<head><title>Hello</title></head>", "Hello"),
            ("<TITLE>Loud</TITLE>", "Loud"),
            ('<title lang="en">With attribute</title>', "With attribute"),
            ("<title>Two\nlines</title>", "Two\nlines"),
            ("<title></title>", ""),
            ("<title>first</title><title>second</title>", "first"),
            ("<p>no title here</p>", None),
            ("<title>never closed", None),
            ("<title never ended", None),
        ],
    )
    def test_examples(self, html: str, expected: str | None) -> None:
        assert extract_title(html) == expected


class TestBodyContent:
    @pytest.mark.parametrize(
        ("html", "expected"),
        [
            ("<html><body>text</body></html>", "text"),
            ('<BODY class="page">text</BODY>', "text"),
            ("<body><script>'</body>'</script>tail</body>", "<script>'</body>'</script>tail"),
            ("<body></body>", ""),
            ("<body>never closed", None),
            ("no body at all</body>", None),
            ("<bodyguard>text</body>", None),
            ("<body never ended</body>", None),
        ],
    )
    def test_examples(self, html: str, expected: str | None) -> None:
        assert body_content(html) == expected


class TestStripScriptAndStyle:
    @pytest.mark.parametrize(
        ("html", "expected"),
        [
            ("a<script>x=1</script>b<style>p{}</style>c", "abc"),
            ("a<SCRIPT type='x'>x=1</SCRIPT>b", "ab"),
            ("a<script>1</script>b<script>2</script>c", "abc"),
            ("a<script>never closed", "a<script>never closed"),
            ("a<scripts>kept</scripts>b", "a<scripts>kept</scripts>b"),
            ("a<style>p{}</style>b<script>x", "ab<script>x"),
            # The end tag may carry whitespace before ``>``.
            ("a<script>x</script >b<style>p{}</style\n>c", "abc"),
            # Another element whose name only starts like script or style is not one.
            ("a<script-x>kept</script-x>b<styled>kept</styled>c", "a<script-x>kept</script-x>b<styled>kept</styled>c"),
            # An opener named inside the other element's text is text there, not a tag.
            ("<style>/* a <script> b */ p{}</style><p>keep</p><script>x</script>", "<p>keep</p>"),
            ("<script>var s = '<style>';</script><p>keep</p><style>p{}</style>", "<p>keep</p>"),
            # An opener inside a comment is not an element; the comment itself stays.
            ("<!-- <script> --><p>keep</p><script>x</script>", "<!-- <script> --><p>keep</p>"),
            (
                "<!--[if IE]><script src=a></script><![endif]--><p>keep</p>",
                "<!--[if IE]><script src=a></script><![endif]--><p>keep</p>",
            ),
            # An opener without its closer stays, and the elements after it are still found.
            ("<!-- never closed<p>keep</p><script>x</script>", "<!-- never closed<p>keep</p>"),
            ("<script>x<p>keep</p><style>p{}</style><p>tail</p>", "<script>x<p>keep</p><p>tail</p>"),
        ],
    )
    def test_examples(self, html: str, expected: str) -> None:
        assert strip_script_and_style(html) == expected


class TestEquivalenceWithTheRegexes:
    _TOKENS = (
        *("<title", "</title>", "<title>", "<TiTle ", "TITLE", "</TITLE>"),
        *("<body", "</body>", "<body>", "<bodyx"),
        *("<script", "</script>", "<SCRIPT ", "<scripts", "<style", "</style>", "<STYLE>", "</STYLE>"),
        *("<", ">", "<>", "<<", ">>", "</", "<p>", "a=b"),
        *("x", " ", "\n", "\r", "\t", "é", "İ", "ſ", "hello world "),
    )

    def test_random_markup_gives_the_same_results(self) -> None:
        rnd = random.Random(2026)
        for _ in range(20_000):
            html = "".join(rnd.choice(self._TOKENS) for _ in range(rnd.randint(0, 16)))
            title = _TITLE_RE.search(html)
            body = _BODY_RE.search(html)

            assert extract_title(html) == (title.group(1) if title else None), html
            assert body_content(html) == (body.group(1) if body else None), html


def _text_the_parser_reads(html: str) -> str:
    """The text of *html* as the parser behind content pruning reads it: script and style hold no text."""
    soup = BeautifulSoup(html, "lxml")
    for element in soup(["script", "style"]):
        element.decompose()
    return re.sub(r"\s+", " ", soup.get_text("")).strip()


class TestStripLeavesTheTextTheParserReads:
    """Randomly composed pages: stripping removes script and style and nothing the parser would read as text."""

    # Each unit is a complete construct, so the parser and the scan agree on where it ends.
    _UNITS = (
        *("text ", "word", "<p>para</p>", "<div>block</div>"),
        *("<script>x=1</script>", "<SCRIPT type='x'>y</SCRIPT>", "<script >z</script >", "<script\n>w</script\n>"),
        *("<script>if (a<b) x();</script>", "<script>var s = '<style>';</script>"),
        *("<style>p{}</style>", "<STYLE>q{}</STYLE >", "<style>/* <script> */ p{}</style>"),
        *("<!-- c -->", "<!-- <script> -->", "<!-- </style> -->", "<!--[if IE]><script src=a></script><![endif]-->"),
        *("<scripts>q</scripts>", "<script-x>r</script-x>", "<styled>s</styled>"),
    )
    _TAILS = ("", "<script>never closed", "<style>never closed", "<!-- never closed", "<script")

    def test_random_pages_keep_their_text(self) -> None:
        rnd = random.Random(2026)
        for _ in range(3_000):
            html = "".join(rnd.choice(self._UNITS) for _ in range(rnd.randint(1, 10))) + rnd.choice(self._TAILS)
            stripped = strip_script_and_style(html)

            assert _text_the_parser_reads(stripped) == _text_the_parser_reads(html), html
            assert strip_script_and_style_bytes(html.encode()).decode() == stripped, html


class TestStripScriptAndStyleBytes:
    def test_removes_the_blocks_of_an_utf8_page(self) -> None:
        page = "<p>é</p><script>x()</script><style>p{}</style><p>中文</p>"

        assert strip_script_and_style_bytes(page.encode()) == "<p>é</p><p>中文</p>".encode()

    @pytest.mark.parametrize(
        ("charset", "text"),
        [("gb18030", "文字"), ("big5", "文字"), ("shift_jis", "日本語"), ("euc-kr", "한국어"), ("iso-8859-1", "café")],
    )
    def test_removes_the_blocks_of_a_page_in_a_charset_that_keeps_ascii(self, charset: str, text: str) -> None:
        page = f"<p>{text}</p><script>x()</script><style>p{{}}</style><p>{text}</p>"

        assert strip_script_and_style_bytes(page.encode(charset)) == f"<p>{text}</p><p>{text}</p>".encode(charset)

    def test_leaves_a_page_in_utf16_as_it_came(self) -> None:
        # The markers are not ASCII bytes in UTF-16: nothing is found, and nothing is cut by mistake.
        page = "<p>text</p><script>x()</script>".encode("utf-16")

        assert strip_script_and_style_bytes(page) == page


@pytest.mark.timeout(10)
class TestHostilePages:
    """Page-size inputs that make the replaced regexes rescan the whole page once per opener."""

    def test_title_openers_without_a_close(self) -> None:
        assert extract_title("<title" * (_PAGE_SIZE // 6)) is None

    def test_body_openers_without_a_tag_end(self) -> None:
        assert body_content("<body" * (_PAGE_SIZE // 5)) is None

    def test_script_openers_without_a_close_stay_in_the_page(self) -> None:
        page = "<script" * (_PAGE_SIZE // 7)

        assert strip_script_and_style(page) == page

    def test_script_openers_closed_only_at_the_very_end_are_one_block(self) -> None:
        assert strip_script_and_style("<script>" * (_PAGE_SIZE // 8) + "</script>tail") == "tail"

    @pytest.mark.parametrize("opener", ["<script", "<style"])
    def test_anti_bot_check_survives_unclosed_blocks_on_a_large_page(self, opener: str) -> None:
        assert is_blocked(200, "<html>" + opener * (_PAGE_SIZE // len(opener))) == (False, "")

    def test_anti_bot_check_survives_unclosed_blocks_on_a_forbidden_page(self) -> None:
        blocked, reason = is_blocked(403, "<html>" + "<script" * (_PAGE_SIZE // 7))

        assert blocked
        assert reason.startswith("HTTP 403 with HTML content")

    def test_comment_openers_without_a_close_stay_in_the_page(self) -> None:
        page = "<!--" * (_PAGE_SIZE // 4)

        assert strip_script_and_style(page) == page

    def test_openers_of_every_kind_without_a_close_stay_in_the_page(self) -> None:
        page = "<script <style <!-- " * (_PAGE_SIZE // 20)

        assert strip_script_and_style(page) == page

    def test_elements_that_end_inside_each_other_go_in_one_pass(self) -> None:
        assert strip_script_and_style("<style><script></style>" * (_PAGE_SIZE // 23)) == ""

    def test_the_bytes_scan_is_as_cheap_on_openers_without_a_close(self) -> None:
        page = b"<script " * (_PAGE_SIZE // 8)

        assert strip_script_and_style_bytes(page) == page
