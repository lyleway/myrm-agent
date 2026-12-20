"""ContentPipeline 测试"""

import pytest

from myrm_agent_harness.toolkits.web_fetch.fetchers.protocols import FetcherType, FetchResult
from myrm_agent_harness.toolkits.web_fetch.processing.pipeline import FEEDS_KEY, ContentPipeline
from myrm_agent_harness.utils.content_sniff import PayloadKind


def test_pipeline_initialization() -> None:
    """测试管道初始化"""
    pipeline = ContentPipeline()

    assert pipeline._md_generator is not None


def test_pipeline_raw_mode() -> None:
    """测试原始 Markdown 模式"""
    pipeline = ContentPipeline(use_raw_markdown=True)

    fetch_result = FetchResult(
        html="<html><body><h1>Title</h1><p>Content with enough text to pass minimum length threshold</p></body></html>",
        url="https://example.com",
        status_code=200,
    )

    doc = pipeline.process(fetch_result)

    assert doc is not None
    assert "Title" in doc.page_content
    assert doc.metadata["url"] == "https://example.com"


def test_pipeline_raw_mode_resolves_links_against_the_page_address() -> None:
    """原始 Markdown 模式把相对链接按页面地址补全"""
    fetch_result = FetchResult(
        html=(
            "<html><body><h1>Title</h1>"
            '<p>Content with enough text to pass minimum length threshold <a href="/docs/a">the docs</a></p>'
            "</body></html>"
        ),
        url="https://example.com/dir/page",
        status_code=200,
    )

    doc = ContentPipeline(use_raw_markdown=True).process(fetch_result)

    assert doc is not None
    assert "[the docs](https://example.com/docs/a)" in doc.page_content


def test_pipeline_pruned_mode() -> None:
    """测试剪枝模式"""
    pipeline = ContentPipeline(use_raw_markdown=False)

    fetch_result = FetchResult(
        html="""
        <html>
            <body>
                <nav>Navigation</nav>
                <main>
                    <article>
                        <h1>Main Title</h1>
                        <p>Important content here with enough text to pass minimum length threshold. This is a longer paragraph to ensure the content is substantial enough for the content pipeline to process correctly. We need more text here to simulate a real article with meaningful content.</p>
                        <p>Another paragraph with additional content to make sure we meet all the thresholds and quality checks in the pipeline. This helps ensure that the pruning filter recognizes this as valuable content worth keeping.</p>
                    </article>
                </main>
                <footer>Footer</footer>
            </body>
        </html>
        """,
        url="https://example.com",
        status_code=200,
    )

    doc = pipeline.process(fetch_result)

    assert doc is not None
    assert doc.page_content != ""


def test_pipeline_with_empty_html() -> None:
    """测试空 HTML 处理"""
    pipeline = ContentPipeline()

    fetch_result = FetchResult(html="", url="https://example.com", status_code=200)

    doc = pipeline.process(fetch_result)

    assert doc is None


def test_pipeline_http_article_content() -> None:
    """测试 HTTP 模式下正文提取逻辑"""
    pipeline = ContentPipeline(use_raw_markdown=False)

    fetch_result = FetchResult(
        html="<html><body><article><p>" + ("This is test content. " * 20) + "</p></article></body></html>",
        url="https://example.com",
        status_code=200,
        fetcher_type=FetcherType.HTTP,
    )

    doc = pipeline.process(fetch_result)
    assert doc is not None
    assert len(doc.page_content) > 0


def test_pipeline_passes_error_page_through() -> None:
    """Pipeline converts error pages to Document — anti-bot detection is in engine layer."""
    pipeline = ContentPipeline()

    fetch_result = FetchResult(
        html="""<html>
            <head><title>404 Not Found</title></head>
            <body>
                <h1>404 Not Found</h1>
                <p>The page you are looking for does not exist. This is an error page with sufficient content.</p>
            </body>
        </html>""",
        url="https://example.com",
        status_code=404,
    )

    doc = pipeline.process(fetch_result)
    assert doc is not None
    assert "404" in doc.page_content


_SENTENCE = "A readable sentence that gives the page enough content to pass the length gate. "


def test_pipeline_reads_the_page_title() -> None:
    """The title metadata is the stripped text of the first title element."""
    fetch_result = FetchResult(
        html=f"<html><head><title>\n  The Page Title \n</title></head><body><p>{_SENTENCE * 3}</p></body></html>",
        url="https://example.com",
    )

    doc = ContentPipeline().process(fetch_result)

    assert doc is not None
    assert doc.metadata["title"] == "The Page Title"


@pytest.mark.timeout(10)
def test_pipeline_survives_title_openers_that_are_never_closed() -> None:
    """A page-sized run of unclosed title openers yields an empty title without rescanning the page for each one."""
    fetch_result = FetchResult(
        html=f"<html><body><article><p>{_SENTENCE * 6}</p></article>" + "<title" * 125_000 + "</body></html>",
        url="https://example.com",
    )

    doc = ContentPipeline().process(fetch_result)

    assert doc is not None
    assert doc.metadata["title"] == ""


_PAGE_URL = "https://example.com/blog/post"
_FEED_LINKS = (
    '<link rel="alternate" type="application/rss+xml" href="/feed.xml">'
    '<link rel="alternate" type="application/atom+xml" href="atom.xml">'
)
_FEED_URLS = ("https://example.com/feed.xml", "https://example.com/blog/atom.xml")


def _article(head: str = "", *, after_head: str = "") -> str:
    return (
        f"<html><head><title>The Page</title>{head}</head>"
        f"<body>{after_head}<article><p>{_SENTENCE * 3}</p></article></body></html>"
    )


@pytest.mark.parametrize("use_raw_markdown", [False, True])
def test_pipeline_lists_the_feeds_the_head_declares_against_the_page_address(use_raw_markdown: bool) -> None:
    doc = ContentPipeline(use_raw_markdown=use_raw_markdown).process(
        FetchResult(html=_article(_FEED_LINKS), url=_PAGE_URL)
    )

    assert doc is not None
    assert doc.metadata[FEEDS_KEY] == _FEED_URLS


@pytest.mark.parametrize("use_raw_markdown", [False, True])
def test_pipeline_text_and_the_other_metadata_do_not_depend_on_the_feed_links(use_raw_markdown: bool) -> None:
    pipeline = ContentPipeline(use_raw_markdown=use_raw_markdown)

    with_feeds = pipeline.process(FetchResult(html=_article(_FEED_LINKS), url=_PAGE_URL))
    without_feeds = pipeline.process(FetchResult(html=_article(), url=_PAGE_URL))

    assert with_feeds is not None
    assert without_feeds is not None
    assert with_feeds.page_content == without_feeds.page_content
    assert without_feeds.metadata == {"url": _PAGE_URL, "title": "The Page", "description": ""}
    assert {key: value for key, value in with_feeds.metadata.items() if key != FEEDS_KEY} == without_feeds.metadata


@pytest.mark.parametrize("use_raw_markdown", [False, True])
def test_pipeline_has_no_feeds_key_when_the_page_declares_none(use_raw_markdown: bool) -> None:
    html = _article('<link rel="stylesheet" href="/site.css">', after_head=_FEED_LINKS)

    doc = ContentPipeline(use_raw_markdown=use_raw_markdown).process(FetchResult(html=html, url=_PAGE_URL))

    assert doc is not None
    assert FEEDS_KEY not in doc.metadata


@pytest.mark.parametrize(
    "fetch_result",
    [
        pytest.param(
            FetchResult(html=f"<rss>{_FEED_LINKS}</rss>", url=_PAGE_URL, headers={"content-type": "text/xml"}),
            id="xml-document",
        ),
        pytest.param(FetchResult(html=_article(_FEED_LINKS), url=_PAGE_URL, kind=PayloadKind.TEXT), id="text-response"),
    ],
)
def test_pipeline_reads_feed_links_only_from_a_converted_web_page(fetch_result: FetchResult) -> None:
    doc = ContentPipeline().process(fetch_result)

    assert doc is not None
    assert FEEDS_KEY not in doc.metadata


@pytest.mark.timeout(10)
def test_pipeline_survives_link_openers_that_are_never_closed() -> None:
    """A page-sized run of unclosed link openers in the head yields no feeds without rescanning the page for each."""
    html = _article("<link " * 12_000)

    doc = ContentPipeline().process(FetchResult(html=html, url=_PAGE_URL))

    assert doc is not None
    assert FEEDS_KEY not in doc.metadata


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
