"""A feed response reaches the model as its entry list, one line each; every other response keeps the reading it had.

The entry list replaces the text of whatever the pipeline takes for a feed, so the cases cover both sides: the shapes
real feeds come in (RSS 2.0, Atom and RDF, declared as RSS, Atom, plain XML or not at all) and the shapes that must come
out as they did before (sitemaps, XML APIs, JSON and JSON Feed, truncated or hostile feed text, a feed with no entry,
HTML under a feed type).
"""

from __future__ import annotations

import json

import pytest

from myrm_agent_harness.toolkits.web_fetch.fetchers.protocols import FetchResult
from myrm_agent_harness.toolkits.web_fetch.processing import pipeline as pipeline_module
from myrm_agent_harness.toolkits.web_fetch.processing.feed import (
    DIGEST_ENTRIES,
    Feed,
    FeedEntry,
    feed_heading,
    format_feed_digest,
    looks_like_feed,
    parse_feed,
)
from myrm_agent_harness.toolkits.web_fetch.processing.pipeline import ContentPipeline
from myrm_agent_harness.toolkits.web_fetch.web_fetch_agent_tools import _fetch_full_content
from myrm_agent_harness.utils.content_sniff import classify_payload
from tests.toolkits.browser._redirect_servers import Reply, serve

_URL = "https://example.org/feed"

_RSS = (
    '<?xml version="1.0" encoding="UTF-8"?>\n<rss version="2.0"><channel><title>Example Blog</title>'
    "<item><title>First</title><link>https://example.com/p/1</link><pubDate>Mon, 01 Dec 2026 10:00:00 GMT</pubDate>"
    "<description>&lt;p&gt;A summary that stays out of the list&lt;/p&gt;</description></item>"
    "<item><title>Second</title><link>https://example.com/p/2</link></item></channel></rss>"
)
_RSS_DIGEST = (
    "Feed: Example Blog | 2 entries\n"
    "- First | https://example.com/p/1 | Mon, 01 Dec 2026 10:00:00 GMT\n"
    "- Second | https://example.com/p/2 | "
)
_RSS_WRAPPED_TITLE = _RSS.replace("<title>Example Blog</title>", "<title>Example\n    Blog</title>")
# The replies link comes before the page link, as Blogger lists them.
_ATOM = (
    '<?xml version="1.0" encoding="utf-8"?><feed xmlns="http://www.w3.org/2005/Atom"><title>Atom Blog</title>'
    '<entry><title>Atom post</title><id>tag:example.com,2026:1</id><link rel="replies" href="https://example.com/a#c"/>'
    '<link href="https://example.com/a"/><updated>2026-12-03T00:00:00Z</updated><summary>Short</summary></entry></feed>'
)
_ATOM_DIGEST = "Feed: Atom Blog | 1 entries\n- Atom post | https://example.com/a | 2026-12-03T00:00:00Z"
_RDF = (
    '<?xml version="1.0"?><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#" '
    'xmlns="http://purl.org/rss/1.0/"><channel rdf:about="https://example.com/"><title>RDF Blog</title></channel>'
    '<item rdf:about="https://example.com/r/1"><title>RDF item</title><link>https://example.com/r/1</link></item>'
    "</rdf:RDF>"
)
_RDF_DIGEST = "Feed: RDF Blog | 1 entries\n- RDF item | https://example.com/r/1 | "

_PROLOG = (
    '\ufeff<?xml version="1.0"?>\n<?xml-stylesheet type="text/xsl" href="feed.xsl"?>\n<!-- generated -->\n'
    '<!DOCTYPE rss PUBLIC "-//Netscape Communications//DTD RSS 0.91//EN" '
    '"http://my.netscape.com/publish/formats/rss-0.91.dtd">\n'
)
_SITEMAP = (
    '<?xml version="1.0"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
    "<url><loc>https://example.com/</loc></url></urlset>"
)
_XML_API = "<response><item><id>1</id></item><item><id>2</id></item></response>"
_JSON_FEED = json.dumps(
    {
        "version": "https://jsonfeed.org/version/1.1",
        "title": "J",
        "items": [{"id": "1", "url": "https://example.com/1"}],
    }
)
_JSON_FEED_FENCED = f"```json\n{json.dumps(json.loads(_JSON_FEED), indent=2, ensure_ascii=False)}\n```"
_FEED_WITHOUT_ENTRIES = '<rss version="2.0"><channel><title>News Feed</title></channel></rss>'
_CUT_FEED = _RSS[:-40]
_ENTITY_FEED = (
    '<?xml version="1.0"?><!DOCTYPE rss [<!ENTITY x "y">]><rss><channel><title>T</title>'
    "<item><title>&x;</title></item></channel></rss>"
)
_HTML_ERROR_PAGE = "<html><body><h1>Service unavailable</h1></body></html>"


def _fenced(xml: str) -> str:
    return f"```xml\n{xml}\n```"


def _response(body: str, content_type: str | None) -> FetchResult:
    """What a fetcher hands over: the payload kind derived the way the fetchers derive it."""
    headers = {} if content_type is None else {"content-type": content_type}
    return FetchResult(
        html=body, url=_URL, headers=headers, kind=classify_payload(content_type, body.encode(errors="replace"))
    )


def _feed(*entries: FeedEntry, title: str = "Blog", total: int | None = None) -> Feed:
    return Feed(title=title, entries=entries, total=len(entries) if total is None else total)


def _entry(title: str = "Post", link: str = "https://e.com/1", guid: str = "g", published: str = "") -> FeedEntry:
    return FeedEntry(title=title, link=link, guid=guid, published=published, body="")


@pytest.mark.parametrize(
    ("content_type", "text", "expected"),
    [
        pytest.param("application/rss+xml", "not even XML", True, id="declared-rss"),
        pytest.param("application/atom+xml; charset=utf-8", "", True, id="declared-atom-with-parameters"),
        pytest.param("Application/RSS+XML", _RSS, True, id="declared-in-capitals"),
        pytest.param("application/xml", _RSS, True, id="xml-rss"),
        pytest.param("application/xml; charset=utf-8", _ATOM, True, id="xml-with-parameters-atom"),
        pytest.param("text/xml", _RDF, True, id="text-xml-rdf"),
        pytest.param("", _RSS, True, id="undeclared-rss"),
        pytest.param("application/xml", _PROLOG + "<rss version='0.91'>", True, id="prolog-is-passed-over"),
        pytest.param("application/xml", '<atom:feed xmlns:atom="http://www.w3.org/2005/Atom"/>', True, id="prefixed"),
        pytest.param("application/xml", _ENTITY_FEED, True, id="root-after-an-internal-subset"),
        pytest.param("application/xml", "<!-- <feed> --><urlset/>", False, id="element-named-in-a-comment"),
        pytest.param("application/xml", "<?pi <feed> ?><urlset/>", False, id="element-named-in-an-instruction"),
        pytest.param("application/xml", "<!--" + "x" * 3_000 + "--><rss/>", False, id="root-past-the-window"),
        pytest.param(
            "application/xml", "<!--" + "x" * 2_037 + "--><rss/>", True, id="root-name-ends-at-the-window-edge"
        ),
        pytest.param(
            "application/xml", "<!--" + "x" * 2_038 + "--><rss/>", False, id="root-name-ends-past-the-window-edge"
        ),
        pytest.param("application/xml", _SITEMAP, False, id="sitemap"),
        pytest.param("application/xml", _XML_API, False, id="xml-api"),
        pytest.param("text/xml", "<!DOCTYPE html><html><body>x</body></html>", False, id="html-under-an-xml-type"),
        pytest.param("application/xml", "", False, id="empty"),
        pytest.param("application/xml", "words, not markup", False, id="not-markup"),
        pytest.param("text/html", _RSS, False, id="declared-html"),
        pytest.param("application/json", _JSON_FEED, False, id="json-feed"),
        pytest.param("text/plain", _RSS, False, id="declared-plain-text"),
        pytest.param("application/octet-stream", _RSS, False, id="declared-opaque"),
    ],
)
def test_a_response_is_a_feed_by_its_declared_type_and_first_element(
    content_type: str, text: str, expected: bool
) -> None:
    assert looks_like_feed(content_type, text) is expected


def test_the_digest_is_a_heading_and_one_line_per_entry_without_the_entry_bodies() -> None:
    for xml, digest in ((_RSS, _RSS_DIGEST), (_ATOM, _ATOM_DIGEST), (_RDF, _RDF_DIGEST)):
        feed = parse_feed(xml, limit=DIGEST_ENTRIES)

        assert feed is not None
        assert format_feed_digest(feed) == digest


def test_every_field_stays_on_one_line_whatever_the_feed_wrote() -> None:
    separators = "a\n\r\t\v\f\x1c\x85\u2028\u2029 b"
    entry = _entry(title=separators, link=f"https://e.com/{separators}", published=separators)

    digest = format_feed_digest(_feed(entry, title=separators))

    assert digest.splitlines() == digest.split("\n")
    assert digest == "Feed: a b | 1 entries\n- a b | https://e.com/a b | a b"


def test_a_vertical_bar_in_a_title_is_kept_and_the_entry_is_still_one_line() -> None:
    assert format_feed_digest(_feed(_entry(title="A | B"))).split("\n")[1] == "- A | B | https://e.com/1 | "


def test_a_title_is_cut_at_200_characters_and_a_date_at_40() -> None:
    entry = _entry(title="x" * 300, published="d" * 80)

    heading, line = format_feed_digest(_feed(entry, title="T" * 300)).split("\n")

    assert heading == f"Feed: {'T' * 200} | 1 entries"
    assert line == f"- {'x' * 200} | https://e.com/1 | {'d' * 40}"


@pytest.mark.parametrize("title", ["", "  \n\t "])
def test_a_feed_without_a_title_is_headed_untitled(title: str) -> None:
    assert feed_heading(_feed(title=title)) == "Feed: (untitled)"


@pytest.mark.parametrize(
    ("link", "guid", "shown"),
    [
        pytest.param("https://e.com/l", "https://e.com/g", "https://e.com/l", id="the-link-wins"),
        pytest.param("", "https://e.com/g", "https://e.com/g", id="http-guid"),
        pytest.param("", "HTTP://E.COM/g", "HTTP://E.COM/g", id="capitals"),
        pytest.param("", "tag:e.com,2026:1", "", id="tag-guid"),
        pytest.param("", "ftp://e.com/f", "", id="not-http"),
        pytest.param("", "Some title", "", id="guid-is-the-title"),
    ],
)
def test_an_entry_without_a_link_shows_its_guid_when_that_is_an_http_address(link: str, guid: str, shown: str) -> None:
    line = format_feed_digest(_feed(_entry(link=link, guid=guid))).split("\n")[1]

    assert line == f"- Post | {shown} | "


@pytest.mark.parametrize(
    ("body", "content_type", "digest"),
    [
        pytest.param(_RSS, "application/xml", _RSS_DIGEST, id="rss-as-xml"),
        pytest.param(_RSS, "text/xml; charset=utf-8", _RSS_DIGEST, id="rss-as-text-xml"),
        pytest.param(_RSS, "application/rss+xml", _RSS_DIGEST, id="rss-as-rss"),
        pytest.param(_RSS, None, _RSS_DIGEST, id="rss-undeclared"),
        pytest.param(_RSS_WRAPPED_TITLE, "application/rss+xml", _RSS_DIGEST, id="title-wrapped-over-lines"),
        pytest.param(_ATOM, "application/atom+xml", _ATOM_DIGEST, id="atom-as-atom"),
        pytest.param(_ATOM, "application/xml", _ATOM_DIGEST, id="atom-as-xml"),
        pytest.param(_RDF, "application/xml", _RDF_DIGEST, id="rdf-as-xml"),
        pytest.param("\n  " + _RSS + "\n\n", "application/rss+xml", _RSS_DIGEST, id="surrounding-white-space"),
    ],
)
def test_a_feed_becomes_its_entry_list_whichever_way_it_is_declared(
    body: str, content_type: str | None, digest: str
) -> None:
    document = ContentPipeline().process(_response(body, content_type))

    assert document is not None
    assert document.page_content == digest
    assert document.metadata == {"url": _URL, "title": digest.partition(" | ")[0], "description": "Feed digest"}


@pytest.mark.parametrize(
    ("body", "content_type", "expected"),
    [
        pytest.param(_SITEMAP, "application/xml", _fenced(_SITEMAP), id="sitemap"),
        pytest.param(_SITEMAP, "Application/XML; Charset=UTF-8", _fenced(_SITEMAP), id="capitals-in-the-header"),
        pytest.param(_XML_API, "text/xml", _fenced(_XML_API), id="xml-api"),
        pytest.param(_FEED_WITHOUT_ENTRIES, "application/xml", _fenced(_FEED_WITHOUT_ENTRIES), id="empty-feed-as-xml"),
        pytest.param(_FEED_WITHOUT_ENTRIES, "application/rss+xml", _FEED_WITHOUT_ENTRIES, id="empty-feed-as-rss"),
        pytest.param(_CUT_FEED, "application/xml", _fenced(_CUT_FEED), id="cut-feed-as-xml"),
        pytest.param(_CUT_FEED, "application/atom+xml", _CUT_FEED, id="cut-feed-as-atom"),
        pytest.param(_ENTITY_FEED, "application/xml", _fenced(_ENTITY_FEED), id="entity-declaration-is-refused"),
        pytest.param(_HTML_ERROR_PAGE, "application/rss+xml", _HTML_ERROR_PAGE, id="html-under-a-feed-type"),
        pytest.param(_JSON_FEED, "application/json", _JSON_FEED_FENCED, id="json-feed"),
        pytest.param(_RSS, "text/plain", _RSS, id="feed-text-declared-plain"),
    ],
)
def test_what_is_not_a_feed_with_entries_is_delivered_as_before(body: str, content_type: str, expected: str) -> None:
    document = ContentPipeline().process(_response(body, content_type))

    assert document is not None
    assert document.page_content == expected


@pytest.mark.parametrize(
    ("body", "content_type"),
    [
        pytest.param(_SITEMAP, "application/xml", id="sitemap"),
        pytest.param(_XML_API, "text/xml", id="xml-api"),
        pytest.param(_JSON_FEED, "application/json", id="json"),
        pytest.param(_RSS, "text/plain", id="plain-text"),
        pytest.param("<html><body><p>" + "text " * 40 + "</p></body></html>", "text/html", id="html"),
    ],
)
def test_a_response_that_does_not_look_like_a_feed_is_never_parsed(
    monkeypatch: pytest.MonkeyPatch, body: str, content_type: str
) -> None:
    parsed: list[str] = []
    monkeypatch.setattr(pipeline_module, "parse_feed", lambda text, **_: parsed.append(text))

    ContentPipeline().process(_response(body, content_type))

    assert parsed == []


@pytest.mark.parametrize("entries", [DIGEST_ENTRIES, DIGEST_ENTRIES + 53], ids=["at-the-cap", "past-the-cap"])
def test_a_long_feed_is_listed_up_to_the_cap_and_says_how_many_it_holds(entries: int) -> None:
    items = "".join(f"<item><title>Post {n}</title><link>https://e.com/{n}</link></item>" for n in range(entries))
    body = f"<rss><channel><title>Long</title>{items}</channel></rss>"

    document = ContentPipeline().process(_response(body, "application/rss+xml"))

    assert document is not None
    lines = document.page_content.split("\n")
    shown = "showing first 200 of 253 entries" if entries > DIGEST_ENTRIES else "200 entries"
    assert lines[0] == f"Feed: Long | {shown}"
    assert len(lines) == DIGEST_ENTRIES + 1
    assert lines[-1].startswith(f"- Post {DIGEST_ENTRIES - 1} | ")


def test_the_pipeline_asks_the_parser_for_no_more_than_the_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    limits: list[int | None] = []

    def spy(text: str, *, limit: int | None = None) -> Feed | None:
        limits.append(limit)
        return parse_feed(text, limit=limit)

    monkeypatch.setattr(pipeline_module, "parse_feed", spy)

    ContentPipeline().process(_response(_RSS, "application/rss+xml"))

    assert limits == [DIGEST_ENTRIES]


@pytest.mark.asyncio
async def test_a_served_feed_reaches_the_model_as_its_entry_list_through_the_real_engine() -> None:
    """The whole chain on a loopback origin: HTTP tier, payload kind, conversion, delivery."""
    with serve({"/feed": Reply(body=_RSS.encode(), content_type="application/rss+xml")}) as site:
        result = await _fetch_full_content([site.url("/feed")], allow_private_networks=True)

    content = result["content"]
    assert isinstance(content, str)
    assert f"\n\n{_RSS_DIGEST}\n\n" in content
    assert "<rss" not in content
