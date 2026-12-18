"""FetchEngine against loopback pages: what a model reads of the markup real sites serve.

Each page is a markup kind that real sites serve, held by a loopback origin and crawled through the whole chain (real
HTTP tier, size bound, block classification, pruning, conversion). The assertions are on the Document a model would be
handed and on the failure the engine remembers for a page it could not read.
"""

from __future__ import annotations

import logging
from unittest.mock import AsyncMock, patch
from urllib.parse import urlsplit

import pytest
from langchain_core.documents import Document

from myrm_agent_harness.toolkits.web_fetch.engine import FetchEngine
from myrm_agent_harness.toolkits.web_fetch.engine.types import FailedResult, FailureKind
from myrm_agent_harness.toolkits.web_fetch.fetchers.http_fetcher import MAX_HTML_BODY_BYTES
from tests.toolkits.browser._redirect_servers import Reply, redirect, serve

pytestmark = pytest.mark.filterwarnings("ignore:The 'strip_cdata' option")

_SENTENCE = (
    "The best way to get startup ideas is not to try to think of startup ideas. "
    "It is to look for problems, preferably problems you have yourself."
)

# A page with a menu, a sidebar and a footer around its article: pruning keeps the article only.
_ARTICLE_WITH_CHROME = (
    "<html><head><title>Harbour notes</title></head><body><nav><ul>"
    + "".join(f'<li><a href="/n{i}">Menu entry {i}</a></li>' for i in range(30))
    + "</ul></nav><article><h1>Harbour notes</h1>"
    + "".join(f"<p>{_SENTENCE}</p>" for _ in range(12))
    + '</article><aside class="sidebar"><ul>'
    + "".join(f'<li><a href="/s{i}">Sidebar story {i}</a></li>' for i in range(20))
    + "</ul></aside><footer>Copyright footer text. Contact the harbour office. Privacy policy. Terms of use.</footer>"
    "</body></html>"
).encode()


def _links(count: int) -> str:
    return "".join(
        f'<li><a href="/papers/{i}">Paper {i}: a long descriptive title about topic number {i} in the field of studies</a></li>'
        for i in range(count)
    )


# An index of papers, about 2,300 visible characters and all of them links, which pruning scores as navigation.
_LINK_INDEX = (
    '<html><head><title>Index of papers</title></head><body><div class="papers"><h1>Index of papers</h1>'
    f"<ul>{_links(30)}</ul></div></body></html>"
).encode()

# A front page: one paragraph of text, then the same links. Pruning keeps the paragraph and drops the links.
_FRONT_PAGE = (
    '<html><head><title>Papers</title></head><body><div class="front">'
    f"<p>{_SENTENCE}</p><ul>{_links(30)}</ul></div></body></html>"
).encode()

# An essay in the table-and-font markup of an old personal site: no <p>, <article>, <main>, <section> or <div class>.
_TABLE_AND_FONT_ESSAY = (
    "<html><head><title>How to do great work</title></head><body bgcolor=#ffffff>"
    '<table border=0 cellspacing=0 cellpadding=0 width=435><tr><td><font size=2 face="verdana">'
    + "<br /><br />".join(_SENTENCE for _ in range(14))
    + "</font></td></tr></table></body></html>"
).encode()

# Markup enough to pass the structural block check, and nothing in it for pruning to keep.
_MENU_ONLY = (
    "<html><head><title>Welcome</title></head><body><div class='page'><nav><ul>"
    + "".join(f'<li><a href="/m{i}">Menu entry {i}</a></li>' for i in range(8))
    + "</ul></nav><footer>Privacy policy | Terms of use | Contact us</footer></div></body></html>"
).encode()

# The inline script alone fills the page's size ceiling, so a cut taken before the script is stripped leaves no text.
_SCRIPT_FILLED_ARTICLE = (
    b"<html><head><title>Long script</title><script>"
    + b"x" * MAX_HTML_BODY_BYTES
    + b"</script></head><body><article><h1>The article</h1>"
    + b"".join(f"<p>{_SENTENCE}</p>".encode() for _ in range(6))
    + b"</article></body></html>"
)


async def _read(body: bytes, path: str = "/page") -> tuple[Document | None, tuple[FailureKind, str] | None]:
    """What a crawl of the page ``path`` serving ``body`` returns, and the failure the engine remembers for it."""
    engine = FetchEngine(allow_private_networks=True)
    try:
        with serve({path: Reply(body=body)}) as site:
            url = site.url(path)
            return await engine.crawl(url, allow_escalation=False), engine.get_failure_reason(url)
    finally:
        await engine.shutdown()


async def test_an_article_is_delivered_without_the_menu_the_sidebar_and_the_footer() -> None:
    doc, failure = await _read(_ARTICLE_WITH_CHROME)

    assert doc is not None and failure is None
    assert doc.page_content.count(_SENTENCE) == 12
    for chrome in ("Menu entry", "Sidebar story", "Copyright footer"):
        assert chrome not in doc.page_content


async def test_a_page_that_is_mostly_links_is_delivered_whole() -> None:
    doc, failure = await _read(_LINK_INDEX)

    assert doc is not None and failure is None
    assert "Paper 0:" in doc.page_content
    assert "Paper 29:" in doc.page_content


async def test_a_front_page_is_delivered_whole_after_the_paragraph_pruning_kept() -> None:
    doc, failure = await _read(_FRONT_PAGE)

    assert doc is not None and failure is None
    assert doc.page_content.startswith(_SENTENCE)
    assert "Paper 29:" in doc.page_content


async def test_a_page_in_table_and_font_markup_is_read() -> None:
    doc, failure = await _read(_TABLE_AND_FONT_ESSAY)

    assert doc is not None and failure is None
    assert doc.page_content.count(_SENTENCE) == 14


async def test_a_page_with_nothing_to_read_is_remembered_as_an_empty_shell() -> None:
    doc, failure = await _read(_MENU_ONLY)

    assert doc is None
    assert failure == ("needs_javascript", "L1 HTTP returned empty shell")


async def test_a_page_whose_script_fills_the_size_ceiling_still_delivers_its_article() -> None:
    doc, failure = await _read(_SCRIPT_FILLED_ARTICLE)

    assert doc is not None and failure is None
    assert doc.page_content.count(_SENTENCE) == 6


async def test_a_redirect_to_a_sign_in_page_is_remembered_as_a_sign_in_wall(caplog: pytest.LogCaptureFixture) -> None:
    """The sign-in form is an ordinary 200 page, so only where the fetch landed shows it is not the page asked for.

    The wall ends the crawl: no escalation to a remote fetcher (it would land on the same wall), no failure counted
    against the site, and the log names the landing without its query string.
    """
    engine = FetchEngine(allow_private_networks=True)
    routes = {
        "/members/report": redirect("/login?next=%2Fmembers%2Freport&token=s3cr3t"),
        "/login": Reply(body=_ARTICLE_WITH_CHROME),
    }
    try:
        with (
            serve(routes) as site,
            patch.object(engine, "_try_escalation", new=AsyncMock(return_value=(None, None))) as escalation,
            patch.object(engine, "_report_feedback", wraps=engine._report_feedback) as report_feedback,
            patch.object(engine._domain_metrics, "record_failure") as record_failure,
            caplog.at_level(logging.INFO),
        ):
            url = site.url("/members/report")
            doc = await engine.crawl(url)
            failure = engine.get_failure_reason(url)
    finally:
        await engine.shutdown()

    assert doc is None
    assert failure == ("needs_login", "Redirected to a sign-in page (/login)")
    assert site.paths() == ["/members/report", "/login"]
    escalation.assert_not_awaited()
    report_feedback.assert_not_called()
    record_failure.assert_not_called()
    (wall,) = [message for message in (record.getMessage() for record in caplog.records) if "Sign-in wall" in message]
    assert f"[login]: {site.url('/login')}" in wall
    assert "s3cr3t" not in wall and "next=" not in wall


@pytest.mark.parametrize(
    ("routes", "visits", "reason"),
    [
        pytest.param(
            {
                "/members/report": redirect("/login?next=%2Fmembers%2Freport"),
                "/login": Reply(body=_ARTICLE_WITH_CHROME),
            },
            ["/members/report", "/login"],
            "Redirected to a sign-in page (/login)",
            id="redirect-to-a-sign-in-page",
        ),
        pytest.param(
            {"/members/report": Reply(status=401, body=b"credentials required")},
            ["/members/report"],
            "HTTP 401",
            id="http-401",
        ),
    ],
)
async def test_a_sign_in_wall_is_not_visited_again_while_the_engine_remembers_it(
    routes: dict[str, Reply], visits: list[str], reason: str
) -> None:
    """A model that ignores the advice not to retry asks again: the site is not visited twice and the reason stays."""
    engine = FetchEngine(allow_private_networks=True)
    try:
        with serve(routes) as site:
            url = site.url("/members/report")
            first = await engine.crawl(url, allow_escalation=False)
            visited = site.paths()
            second = await engine.crawl(url, allow_escalation=False)
            failure = engine.get_failure_reason(url)
            revisited = site.paths()
    finally:
        await engine.shutdown()

    assert first is None and second is None
    assert visited == revisited == visits
    assert failure == ("needs_login", reason)


async def _crawl_beside_an_article(deep: bytes) -> tuple[dict[str, Document], FailedResult]:
    """The Documents (by path) a batch of the article page and a JSON page serving ``deep`` delivers, and its failures."""
    engine = FetchEngine(allow_private_networks=True)
    try:
        routes = {
            "/article": Reply(body=_ARTICLE_WITH_CHROME),
            "/deep": Reply(body=deep, content_type="application/json"),
        }
        with serve(routes) as site:
            pages, failed = await engine.crawl_many([site.url("/article"), site.url("/deep")], allow_escalation=False)
    finally:
        await engine.shutdown()
    return {urlsplit(url).path: doc for url, doc in pages}, failed


async def test_a_batch_keeps_its_other_pages_when_one_json_shaped_page_is_nested_past_the_parser_limit() -> None:
    """Such a body is hostile or broken content, not a fault of the crawl: it must not cost the batch its other pages."""
    delivered, failed = await _crawl_beside_an_article(("[" * 12_000 + "]" * 12_000).encode())

    assert failed == []
    assert delivered["/article"].page_content.count(_SENTENCE) == 12
    assert not delivered["/deep"].page_content.startswith("```json")


async def test_a_json_page_nested_to_the_parser_limit_is_delivered_as_its_compact_text() -> None:
    """Indented, this 18 KB body would be 162 million characters in the process; the page is as long as the body."""
    nested = "[" * 9_000 + "]" * 9_000
    delivered, failed = await _crawl_beside_an_article(nested.encode())

    assert failed == []
    assert delivered["/article"].page_content.count(_SENTENCE) == 12
    assert delivered["/deep"].page_content == f"```json\n{nested}\n```"


async def test_a_sign_in_page_that_was_asked_for_is_read_like_any_page() -> None:
    doc, failure = await _read(_ARTICLE_WITH_CHROME, path="/login")

    assert doc is not None and failure is None
    assert doc.page_content.count(_SENTENCE) == 12
