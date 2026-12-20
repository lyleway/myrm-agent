"""Markdown the HTML-to-Markdown converter writes for each kind of element."""

from __future__ import annotations

from collections.abc import Callable
from typing import cast

import pytest

from myrm_agent_harness.toolkits.web_fetch.processing.html_to_markdown import HTML2Markdown

_BASE = "https://e.com/dir/"

_BLOCKS = [
    pytest.param("<h1>Title</h1>", "# Title\n", id="heading-1"),
    pytest.param("<h6>Small</h6>", "###### Small\n", id="heading-6"),
    pytest.param("<h2> </h2><p>x</p>", "x\n", id="empty-heading-is-dropped"),
    pytest.param("<p> </p><p>a</p>", "a\n", id="empty-paragraph-is-dropped"),
    pytest.param("<p>a</p><p>b</p>", "a\n\nb\n", id="paragraphs-are-separated-by-a-blank-line"),
    pytest.param("<p>a</p><hr><p>b</p>", "a\n\n* * *\n\nb\n", id="horizontal-rule"),
    pytest.param("<blockquote>one<br>two</blockquote>", "> one\n> two\n", id="blockquote"),
    pytest.param("<blockquote> </blockquote><p>x</p>", "x\n", id="empty-blockquote-is-dropped"),
    pytest.param("<div>a</div><div>b</div>", "a\n\nb\n", id="div"),
    pytest.param("<div> </div><p>x</p>", "x\n", id="empty-div-is-dropped"),
    pytest.param("<section>a</section><section>b</section>", "a\n\nb\n", id="other-block-tag"),
    pytest.param("<section> </section><p>x</p>", "x\n", id="empty-block-tag-is-dropped"),
    pytest.param("<span>a</span><span>b</span>", "ab\n", id="inline-tag-adds-no-break"),
]

_CODE = [
    pytest.param(
        '<pre><code class="language-python">print(1)</code></pre>', "```python\nprint(1)\n```\n", id="language-"
    ),
    pytest.param('<pre><code class="lang-js">x</code></pre>', "```js\nx\n```\n", id="lang-"),
    pytest.param('<pre><code class="hl other">x</code></pre>', "```\nx\n```\n", id="class-without-a-language"),
    pytest.param("<pre><code>x = 1\ny = 2</code></pre>", "```\nx = 1\ny = 2\n```\n", id="pre-code"),
    pytest.param("<pre>a\n  b</pre>", "```\na\n  b\n```\n", id="pre-keeps-indentation"),
    pytest.param("<pre>a\n</pre>", "```\na\n```\n", id="pre-ending-in-a-newline"),
    pytest.param("<p>use <code>x</code> here</p>", "use `x` here\n", id="inline-code"),
    pytest.param("<p>a<code></code>b</p>", "ab\n", id="empty-inline-code-is-dropped"),
    pytest.param("<p><code>a`b</code></p>", "``a`b``\n", id="backtick-inside-code"),
    pytest.param("<p><code>`a`</code></p>", "`` `a` ``\n", id="backtick-at-the-edge-of-code"),
    pytest.param("<p><code>a``b</code></p>", "```a``b```\n", id="fence-is-longer-than-the-longest-backtick-run"),
]

_INLINE = [
    pytest.param("<p><em>a</em> <i>b</i> <u>c</u></p>", "_a_ _b_ _c_\n", id="emphasis"),
    pytest.param("<p>a<em> </em>b</p>", "ab\n", id="empty-emphasis-is-dropped"),
    pytest.param("<p><strong>a</strong> <b>b</b></p>", "**a** **b**\n", id="strong"),
    pytest.param("<p>a<b></b>b</p>", "ab\n", id="empty-strong-is-dropped"),
    pytest.param("<p><s>a</s> <del>b</del> <strike>c</strike></p>", "~~a~~ ~~b~~ ~~c~~\n", id="strikethrough"),
    pytest.param("<p>a<s> </s>b</p>", "ab\n", id="empty-strikethrough-is-dropped"),
    pytest.param("<p>x<sup>2</sup></p>", "x2\n", id="superscript-is-plain-text"),
    pytest.param("<p>H<sub>2</sub>O</p>", "H2O\n", id="subscript-is-plain-text"),
    pytest.param("<p>he said <q>hi</q></p>", 'he said "hi"\n', id="quotation"),
    pytest.param("<p>a<q> </q>b</p>", "ab\n", id="empty-quotation-is-dropped"),
    pytest.param('<p><abbr title="x">HTML</abbr></p>', "HTML\n", id="abbreviation"),
    pytest.param("<p>a &amp; b &lt; c</p>", "a & b < c\n", id="entities-are-unescaped"),
]

_LISTS = [
    pytest.param("<ul><li>a</li><li>b<br>c</li><li> </li></ul>", "* a\n* b\n  c\n", id="bullets"),
    pytest.param("<ul></ul><p>x</p>", "x\n", id="empty-bullet-list-is-dropped"),
    pytest.param("<ul><li>a<ul><li>b</li></ul></li></ul>", "* a\n\n  * b\n", id="nested-bullets"),
    pytest.param("<ol><li>a</li><li>b</li></ol>", "1. a\n2. b\n", id="numbered"),
    pytest.param('<ol start="9"><li>a</li><li>b</li></ol>', "9. a\n10. b\n", id="numbered-from-start"),
    pytest.param('<ol start="9"><li>a<br>b</li></ol>', "9. a\n   b\n", id="continuation-lines-align-to-the-number"),
    pytest.param(
        '<ol start="9"><li>a</li><li>b<br>c</li></ol>', "9. a\n10. b\n    c\n", id="wider-number-wider-indent"
    ),
    pytest.param("<ol><li> </li><li>a</li></ol>", "1. a\n", id="empty-item-takes-no-number"),
    pytest.param("<ol></ol><p>x</p>", "x\n", id="empty-numbered-list-is-dropped"),
    pytest.param("<li>loose</li>", "loose\n", id="item-outside-a-list"),
]

_LINKS_AND_IMAGES = [
    pytest.param('<a href="https://e.com/x">t</a>', "[t](https://e.com/x)\n", id="link"),
    pytest.param('<a href="https://e.com/x" title="T">t</a>', '[t](https://e.com/x "T")\n', id="link-title"),
    pytest.param('<a href="https://e.com/x"></a>', "[https://e.com/x](https://e.com/x)\n", id="link-text-is-the-url"),
    pytest.param('<a href="x">t</a>', "[t](https://e.com/dir/x)\n", id="relative-link-resolves-against-the-base"),
    pytest.param('<a href="#top">t</a>', "t\n", id="in-page-anchor-keeps-only-the-text"),
    pytest.param('<a href="mailto:a@b.c">mail</a>', "mail\n", id="mailto-keeps-only-the-text"),
    pytest.param('<img src="https://e.com/a.png" alt="A">', "![A](https://e.com/a.png)\n", id="image"),
    pytest.param(
        '<img src="https://e.com/a.png" alt="A" title="T">', '![A](https://e.com/a.png "T")\n', id="image-title"
    ),
    pytest.param('<img src="https://e.com/a.png">', "![](https://e.com/a.png)\n", id="image-without-alt"),
    pytest.param('<img src="y.png" alt="Y">', "![Y](https://e.com/dir/y.png)\n", id="relative-image-resolves"),
]

_DOCUMENT = [
    pytest.param("<p>a<!-- hidden -->b</p>", "ab\n", id="comments-are-removed"),
    pytest.param(
        "<head><title>t</title></head><script>x</script><style>y</style><p>a</p>", "a\n", id="head-script-style-removed"
    ),
    pytest.param("<html><head></head><body><p>in</p></body></html>", "in\n", id="only-the-body-is-converted"),
    pytest.param("", "", id="empty-input"),
    pytest.param("<p> </p>", "", id="whitespace-only-document"),
    pytest.param('<p>a</p><p style="broken; display:none">hidden</p>', "a\n", id="hidden-style-after-a-broken-one"),
]


def _convert(html: str, baseurl: str = "", *, ignore_images: bool = False) -> str:
    return HTML2Markdown(baseurl, ignore_images=ignore_images).handle(html)


@pytest.mark.parametrize(("html", "markdown"), [*_BLOCKS, *_CODE, *_INLINE, *_LISTS, *_DOCUMENT])
def test_element_becomes_markdown(html: str, markdown: str) -> None:
    assert _convert(html) == markdown


@pytest.mark.parametrize(("html", "markdown"), _LINKS_AND_IMAGES)
def test_link_and_image_become_markdown(html: str, markdown: str) -> None:
    assert _convert(html, _BASE) == markdown


def test_relative_url_stays_as_written_without_a_base() -> None:
    assert _convert('<a href="/x">t</a><img src="/a.png" alt="A">') == "[t](/x)![A](/a.png)\n"


def test_images_are_dropped_on_request() -> None:
    assert _convert('<p>a<img src="x.png" alt="A">b</p>', ignore_images=True) == "ab\n"


# ``ignore_images`` is the one option the converter has; a name it does not know must fail loudly, not be dropped.
_UNKNOWN_OPTIONS: list[tuple[str, object]] = [
    ("ignore_image", True),
    ("ignore_emphasis", True),
    ("ignore_links", True),
    ("single_line_break", True),
    ("include_sup_sub", True),
    ("preserve_tags", {"pre"}),
]


# The class seen as a callable of any arguments, so a call its signature forbids can be written and checked.
_construct = cast("Callable[..., HTML2Markdown]", HTML2Markdown)


@pytest.mark.parametrize(("option", "value"), _UNKNOWN_OPTIONS)
def test_an_option_the_converter_does_not_have_is_refused(option: str, value: object) -> None:
    with pytest.raises(TypeError):
        _construct(**{option: value})


def test_ignore_images_cannot_be_given_by_position() -> None:
    with pytest.raises(TypeError):
        _construct("", True)
