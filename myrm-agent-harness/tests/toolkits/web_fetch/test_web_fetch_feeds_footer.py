"""A page whose head declares feeds ends its block in the web_fetch result with one ``Feeds:`` line.

The line is part of the page's block, inside the untrusted boundary, and it survives the cut of a long page. A page that
declares no feed is delivered exactly as it was before the line existed.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping

import pytest
from langchain_core.documents import Document

from myrm_agent_harness.toolkits.web_fetch import FetchEngine, web_fetch_tools
from myrm_agent_harness.toolkits.web_fetch.fetchers.protocols import FetchResult
from myrm_agent_harness.toolkits.web_fetch.processing import spill as spill_mod
from myrm_agent_harness.toolkits.web_fetch.processing.full_content_delivery import FetchedPage, plan_full_content
from myrm_agent_harness.toolkits.web_fetch.processing.pipeline import FEEDS_KEY, ContentPipeline
from myrm_agent_harness.toolkits.web_fetch.web_fetch_agent_tools import _fetch_full_content
from tests.toolkits.browser._redirect_servers import Reply, serve

_ENVELOPE = re.compile(
    r'\[SECURITY NOTICE: [^\n]*\]\n<<<UNTRUSTED_DATA id="(?P<id>[0-9a-f]+)">>>\nSource: web_fetch\n---\n(?P<payload>.*)\n'
    r'<<<END_UNTRUSTED_DATA id="(?P=id)">>>(?P<outside>.*)',
    re.DOTALL,
)

_URL = "https://a.test/blog/post"
_FEEDS = ("https://a.test/feed.xml", "https://a.test/atom.xml")
_FEEDS_LINE = "Feeds: https://a.test/feed.xml | https://a.test/atom.xml"


def _page(url: str, body: str, *, feeds: object = None) -> Document:
    metadata: dict[str, object] = {"url": url, "title": "Post"}
    if feeds is not None:
        metadata[FEEDS_KEY] = feeds
    return Document(page_content=body, metadata=metadata)


def _split(content: object) -> tuple[str, str]:
    """(payload inside the untrusted envelope, text after it)."""
    assert isinstance(content, str)
    match = _ENVELOPE.fullmatch(content)
    assert match is not None, content[:300]
    return match["payload"], match["outside"]


async def _read(monkeypatch: pytest.MonkeyPatch, pages: Mapping[str, Document]) -> tuple[str, str]:
    """``_split`` of the result of a tool call that reads ``pages``."""

    async def crawl_many(
        urls: list[str], *, max_parsed_chars: int | None
    ) -> tuple[list[tuple[str, Document]], list[tuple[str, None]]]:
        return [(url, pages[url]) for url in urls], []

    monkeypatch.setattr(web_fetch_tools, "crawl_many", crawl_many)
    return _split((await _fetch_full_content(list(pages)))["content"])


@pytest.fixture
def nothing_stored() -> Iterator[None]:
    """No store for the full text: a long page is delivered as its cut preview only."""
    previous = spill_mod._evicted_callbacks_var.get()
    spill_mod._evicted_callbacks_var.set(None)
    yield
    spill_mod._evicted_callbacks_var.set(previous)


@pytest.mark.asyncio
async def test_a_page_that_declares_feeds_ends_its_block_with_one_feeds_line(monkeypatch: pytest.MonkeyPatch) -> None:
    payload, outside = await _read(monkeypatch, {_URL: _page(_URL, "alpha", feeds=_FEEDS)})

    assert payload == f"【1】 URL: {_URL} | Title: Post\n\nalpha\n\n{_FEEDS_LINE}\n\n"
    assert "Feeds:" not in outside


@pytest.mark.asyncio
async def test_a_page_without_feeds_is_delivered_byte_for_byte_as_before(monkeypatch: pytest.MonkeyPatch) -> None:
    payload, _ = await _read(monkeypatch, {_URL: _page(_URL, "alpha")})

    before = plan_full_content(
        [FetchedPage(url=_URL, title="Post", body="alpha", source_truncated=False)], [], indices=None
    )
    assert payload == before.visible_text


@pytest.mark.asyncio
@pytest.mark.parametrize("feeds", [(), "https://a.test/feed.xml"], ids=["empty-tuple", "bare-string"])
async def test_a_feeds_value_that_lists_no_address_adds_no_line(monkeypatch: pytest.MonkeyPatch, feeds: object) -> None:
    payload, _ = await _read(monkeypatch, {_URL: _page(_URL, "alpha", feeds=feeds)})

    assert payload == f"【1】 URL: {_URL} | Title: Post\n\nalpha\n\n"


@pytest.mark.asyncio
async def test_only_the_pages_that_declare_feeds_get_the_line(monkeypatch: pytest.MonkeyPatch) -> None:
    first, second = "https://a.test/1", "https://b.test/2"

    payload, _ = await _read(monkeypatch, {first: _page(first, "alpha", feeds=_FEEDS), second: _page(second, "beta")})

    assert payload == (
        f"【1】 URL: {first} | Title: Post\n\nalpha\n\n{_FEEDS_LINE}\n\n【2】 URL: {second} | Title: Post\n\nbeta\n\n"
    )


@pytest.mark.asyncio
async def test_the_line_survives_the_cut_of_a_long_page(monkeypatch: pytest.MonkeyPatch, nothing_stored: None) -> None:
    body = "\n".join(f"line {number:05d} {'x' * 60}" for number in range(3_000))

    payload, _ = await _read(monkeypatch, {_URL: _page(_URL, body, feeds=_FEEDS)})

    assert "[Truncated:" in payload
    assert payload.endswith(f"\n\n{_FEEDS_LINE}\n\n")


@pytest.mark.asyncio
async def test_the_feeds_of_a_converted_page_reach_the_result_and_its_text_stays_whole(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    html = (
        '<html><head><title>Post</title><link rel="alternate" type="application/rss+xml" href="/feed.xml"></head>'
        f"<body><article><p>{'A readable sentence for the page. ' * 10}</p></article></body></html>"
    )
    document = ContentPipeline().process(FetchResult(html=html, url=_URL))
    assert document is not None

    payload, _ = await _read(monkeypatch, {_URL: document})

    assert f"\n\n{document.page_content}\n\nFeeds: https://a.test/feed.xml\n\n" in payload


_SERVED_PAGE = (
    '<html><head><title>Harbour notes</title><link rel="alternate" type="application/rss+xml" href="/notes.xml">'
    '<link rel="alternate" type="application/atom+xml" href="http://feeds.example.org/notes.atom"></head>'
    "<body><article><h1>Harbour notes</h1>"
    + "".join("<p>The harbour office keeps the tide tables on the board by the door.</p>" for _ in range(8))
    + "</article></body></html>"
).encode()


@pytest.mark.asyncio
async def test_a_served_page_reaches_the_model_through_the_real_engine_with_its_feeds_line() -> None:
    """The whole chain on a loopback origin: HTTP tier, conversion, delivery."""
    with serve({"/post": Reply(body=_SERVED_PAGE)}) as site:
        result = await _fetch_full_content([site.url("/post")], allow_private_networks=True)
        feeds_line = f"Feeds: {site.url('/notes.xml')} | http://feeds.example.org/notes.atom"

    payload, outside = _split(result["content"])
    assert payload.endswith(f"\n\n{feeds_line}\n\n")
    assert "Feeds:" not in outside


@pytest.mark.asyncio
async def test_a_page_read_again_from_the_shared_engines_memory_keeps_its_feeds_line(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A model that reads the page a second time is served from the shared engine's memory: the feeds stay with it."""
    engine = FetchEngine(allow_private_networks=True)
    monkeypatch.setattr(web_fetch_tools, "crawl_many", engine.crawl_many)
    try:
        with serve({"/post": Reply(body=_SERVED_PAGE)}) as site:
            first = await _fetch_full_content([site.url("/post")])
            second = await _fetch_full_content([site.url("/post")])
            visits = site.paths()
            feeds_line = f"Feeds: {site.url('/notes.xml')} | http://feeds.example.org/notes.atom"
    finally:
        await engine.shutdown()

    assert visits == ["/post"]
    for result in (first, second):
        payload, outside = _split(result["content"])
        assert payload.endswith(f"\n\n{feeds_line}\n\n")
        assert "Feeds:" not in outside
