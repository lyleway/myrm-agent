"""Unit tests for RSS wiki source sync."""

from __future__ import annotations

import socket
import time
from collections.abc import Iterator
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.services.wiki.source_sync import rss
from app.services.wiki.source_sync.rss import sync_rss_feeds_to_wiki
from app.services.wiki.source_sync.schemas import WikiSourceSyncResult
from tests.support.loopback_origin import LoopbackOrigin, page, redirect

_UNREACHABLE = "the address could not be reached"


def _publish_mock(
    *, written: bool = True, skipped: bool = False, conflict_skipped: bool = False, security_blocked: bool = False
) -> AsyncMock:
    """A publication that wrote its file unless the flags say what else the raw gate answered."""
    return AsyncMock(
        return_value=MagicMock(
            written=written, skipped=skipped, conflict_skipped=conflict_skipped, security_blocked=security_blocked
        )
    )


def _published_content(publish: AsyncMock) -> str:
    """The markdown the last publication carried."""
    call = publish.await_args
    assert call is not None
    content = call.kwargs["content"]
    assert isinstance(content, str)
    return content


async def _sync_feed(body: str, *, publish: AsyncMock | None = None) -> tuple[WikiSourceSyncResult, AsyncMock]:
    """Sync one feed whose server answers with ``body``; returns the run result and the mocked publish call."""
    if publish is None:
        publish = _publish_mock()
    response = MagicMock()
    response.text = body
    with (
        patch("app.services.wiki.source_sync.rss.fetch_configured_url", AsyncMock(return_value=response)),
        patch("app.services.wiki.source_sync.rss.publish_source_markdown", publish),
    ):
        result = await sync_rss_feeds_to_wiki(
            MagicMock(),
            feed_urls=["https://example.com/feed.xml"],
            max_items=5,
            auto_compile=False,
            compiler_enqueue=None,
        )
    return result, publish


async def _sync_urls(feed_urls: list[str]) -> tuple[WikiSourceSyncResult, AsyncMock]:
    """Sync the feeds at ``feed_urls`` over the network; only the publication is mocked."""
    publish = _publish_mock()
    with patch("app.services.wiki.source_sync.rss.publish_source_markdown", publish):
        result = await sync_rss_feeds_to_wiki(
            MagicMock(), feed_urls=feed_urls, max_items=5, auto_compile=False, compiler_enqueue=None
        )
    return result, publish


def _rss_item(description: str) -> str:
    return (
        '<?xml version="1.0"?><rss version="2.0"><channel><item><title>T</title><guid>g</guid>'
        f"<description><![CDATA[{description}]]></description></item></channel></rss>"
    )


@pytest.mark.asyncio
async def test_sync_rss_skips_invalid_url() -> None:
    structure = MagicMock()
    result = await sync_rss_feeds_to_wiki(
        structure,
        feed_urls=["ftp://bad.example/feed"],
        max_items=5,
        auto_compile=False,
        compiler_enqueue=None,
    )
    assert result.failed == 1
    assert result.published == 0


@pytest.mark.asyncio
async def test_a_blank_feed_address_is_ignored_and_fails_nothing() -> None:
    result, publish = await _sync_urls(["", "   "])

    assert (result.published, result.skipped, result.failed, result.errors) == (0, 0, 0, [])
    publish.assert_not_awaited()


@pytest.mark.asyncio
async def test_sync_rss_publishes_atom_entry() -> None:
    atom = """<?xml version="1.0"?>
    <feed xmlns="http://www.w3.org/2005/Atom">
      <entry>
        <title>Hello</title>
        <id>entry-1</id>
        <summary>Body text</summary>
        <link href="https://example.com/a"/>
      </entry>
    </feed>
    """
    result, publish = await _sync_feed(atom)

    assert result.published == 1
    publish.assert_awaited_once()


@pytest.mark.asyncio
async def test_sync_rss_publishes_the_text_of_an_html_entry_body() -> None:
    result, publish = await _sync_feed(_rss_item("<p>Hello <b>world</b></p>"))

    assert result.published == 1
    assert "# T\n\nHello  world\n" in _published_content(publish)


@pytest.mark.asyncio
async def test_sync_rss_reads_an_entry_body_of_unterminated_tags_in_linear_time() -> None:
    # A tag pattern that rescans the rest of the body from every "<" takes ~20 s on 200,000 of them (a 200 KB feed),
    # all of it on the event loop; the bound is far above the linear cost and far below the quadratic one.
    run = "<" * 200_000 + " tail"
    started = time.perf_counter()

    result, publish = await _sync_feed(_rss_item(run))

    assert time.perf_counter() - started < 2.0
    assert result.published == 1
    assert run in _published_content(publish)


# What each shape of feed turns into: the title, link and body of an entry, and the two keys that decide whether a later
# sync meets the entry again (``external_id`` is the frontmatter key of its wiki file, ``slug`` the file's name). The
# expected values were produced by the parser this sync used before the shared feed parser took over: raw/ already holds
# files under these keys, so a change to any of them would write every entry of every subscribed feed a second time.
_RSS_2_0 = """<?xml version="1.0"?>
<rss version="2.0"><channel><title>Blog</title>
  <item><title>First</title><link>https://example.com/p/1</link><guid isPermaLink="false">post-1</guid>
    <description><![CDATA[<p>Hello <b>world</b></p>]]></description><pubDate>Mon, 01 Dec 2026 10:00:00 GMT</pubDate></item>
  <item><title>Second</title><link>https://example.com/p/2</link><guid>https://example.com/p/2?ref=rss</guid>
    <description>Plain text</description></item>
  <item><title>Blank guid</title><link>https://example.com/p/3</link><guid> </guid><description>d</description></item>
  <item><title>Long</title><guid>https://example.com/archive/2026/12/a-post-whose-address-runs-past-the-eighty-character-slug</guid></item>
</channel></rss>"""

_ATOM = """<?xml version="1.0"?>
<feed xmlns="http://www.w3.org/2005/Atom"><title>Blog</title>
  <entry><title>With id</title><id>tag:example.com,2026:1</id><link href="https://example.com/a"/>
    <summary>Summary wins</summary><content type="html">Content loses</content></entry>
  <entry><title>Content only</title><id>tag:example.com,2026:2</id><link href="https://example.com/b"/>
    <content>Only content</content></entry>
  <entry><title>No id</title><link href="https://example.com/c"/><summary>s</summary></entry>
</feed>"""

_RDF = """<?xml version="1.0"?>
<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#" xmlns="http://purl.org/rss/1.0/">
  <channel rdf:about="https://example.com/"><title>Blog</title></channel>
  <item rdf:about="https://example.com/r/1"><title>RDF item</title><link>https://example.com/r/1</link>
    <description>d</description></item>
</rdf:RDF>"""

_TITLE_ONLY = """<?xml version="1.0"?>
<rss version="2.0"><channel><item><title>Only a title</title><description>d</description></item>
  <item><description>No title either</description></item></channel></rss>"""

_NAMESPACED = """<?xml version="1.0"?>
<wrapper xmlns:x="urn:example:x"><x:section><x:Entry><x:Title>Nested</x:Title><x:GUID>n-1</x:GUID>
  <x:Summary>deep</x:Summary></x:Entry></x:section></wrapper>"""

# Outside the pinned set, on purpose: Blogger lists an entry's comment feed, edit and self addresses before the page, and
# the parser this sync used before took the first link whatever its ``rel``, so the link of such an entry was a feed.
_BLOGGER = """<?xml version="1.0"?>
<feed xmlns="http://www.w3.org/2005/Atom"><title>Blog</title>
  <entry><id>tag:blogger.com,1999:blog-1.post-1</id><title>Has an id</title>
    <link rel="replies" type="application/atom+xml" href="https://b.example/feeds/1/comments/default"/>
    <link rel="edit" type="application/atom+xml" href="https://b.example/feeds/1/default"/>
    <link rel="self" type="application/atom+xml" href="https://b.example/feeds/1/default"/>
    <link rel="alternate" type="text/html" href="https://b.example/1.html"/><summary>s</summary></entry>
  <entry><title>Has no id</title>
    <link rel="replies" type="application/atom+xml" href="https://b.example/feeds/2/comments/default"/>
    <link rel="alternate" type="text/html" href="https://b.example/2.html"/><summary>s</summary></entry>
</feed>"""

_SITEMAP = """<?xml version="1.0"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"><url><loc>https://example.com/</loc></url></urlset>"""

_FEED_URL = "https://example.com/feed.xml"

_Entry = tuple[str, str, str, str, str]  # title, link, body, external_id, slug


async def _read_entries(feed: str, *, limit: int = 10) -> list[_Entry]:
    response = MagicMock()
    response.text = feed
    with patch("app.services.wiki.source_sync.rss.fetch_configured_url", AsyncMock(return_value=response)):
        entries = await rss._fetch_feed_entries(_FEED_URL, limit=limit)
    return [(e.title, e.link, e.body, e.external_id, e.slug) for e in entries]


@pytest.mark.parametrize(
    ("feed", "expected"),
    [
        pytest.param(
            _RSS_2_0,
            [
                ("First", "https://example.com/p/1", "Hello  world", "post-1", "post-1"),
                (
                    "Second",
                    "https://example.com/p/2",
                    "Plain text",
                    "https://example.com/p/2?ref=rss",
                    "https___example.com_p_2_ref_rss",
                ),
                # A blank guid is no guid: the key falls through to the link.
                ("Blank guid", "https://example.com/p/3", "d", "https://example.com/p/3", "https___example.com_p_3"),
                # The slug is the last 80 characters of the sanitised key, the key itself stays whole.
                (
                    "Long",
                    "",
                    "",
                    "https://example.com/archive/2026/12/a-post-whose-address-runs-past-the-eighty-character-slug",
                    "ple.com_archive_2026_12_a-post-whose-address-runs-past-the-eighty-character-slug",
                ),
            ],
            id="rss-2.0-guid",
        ),
        pytest.param(
            _ATOM,
            [
                # The summary is the body when there is one; the content is the body only without it.
                ("With id", "https://example.com/a", "Summary wins", "tag:example.com,2026:1", "tag_example.com_2026_1"),
                ("Content only", "https://example.com/b", "Only content", "tag:example.com,2026:2", "tag_example.com_2026_2"),
                ("No id", "https://example.com/c", "s", "https://example.com/c", "https___example.com_c"),
            ],
            id="atom-id",
        ),
        pytest.param(
            _RDF,
            [("RDF item", "https://example.com/r/1", "d", "https://example.com/r/1", "https___example.com_r_1")],
            id="rdf-link",
        ),
        pytest.param(
            _TITLE_ONLY,
            [
                ("Only a title", "", "d", "Only a title", "Only_a_title"),
                # Without a title either, the placeholder title is the key.
                ("(untitled)", "", "No title either", "(untitled)", "_untitled_"),
            ],
            id="title-only",
        ),
        pytest.param(_NAMESPACED, [("Nested", "", "deep", "n-1", "n-1")], id="namespaced-nested-entry"),
    ],
)
@pytest.mark.asyncio
async def test_an_entry_keeps_the_text_and_keys_earlier_syncs_gave_it(feed: str, expected: list[_Entry]) -> None:
    assert await _read_entries(feed) == expected


@pytest.mark.asyncio
async def test_only_the_first_entries_up_to_the_limit_are_read() -> None:
    assert [entry[3] for entry in await _read_entries(_RSS_2_0, limit=2)] == ["post-1", "https://example.com/p/2?ref=rss"]


@pytest.mark.asyncio
async def test_the_link_of_an_entry_is_its_page_not_a_feed_listed_before_it() -> None:
    assert await _read_entries(_BLOGGER) == [
        (
            "Has an id",
            "https://b.example/1.html",
            "s",
            "tag:blogger.com,1999:blog-1.post-1",
            "tag_blogger.com_1999_blog-1.post-1",
        ),
        # The one key that moves: an entry with no guid and no id is keyed by its link, now the page and not the comment feed.
        ("Has no id", "https://b.example/2.html", "s", "https://b.example/2.html", "https___b.example_2.html"),
    ]


@pytest.mark.parametrize(
    "body",
    [
        pytest.param('{"version": "https://jsonfeed.org/version/1.1", "items": []}', id="json-feed"),
        pytest.param("<rss><channel><item><title>cut off", id="truncated"),
        pytest.param(
            '<!DOCTYPE rss [<!ENTITY e SYSTEM "file:///etc/hostname">]><rss><channel><item><title>&e;</title></item></channel></rss>',
            id="entity",
        ),
    ],
)
@pytest.mark.asyncio
async def test_a_response_that_is_not_a_feed_fails_the_feed_with_one_text(body: str) -> None:
    result, publish = await _sync_feed(body)

    assert (result.published, result.failed) == (0, 1)
    assert result.errors == ["https://example.com/feed.xml: the response is not a feed"]
    publish.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_document_without_entries_publishes_nothing_and_fails_nothing() -> None:
    result, publish = await _sync_feed(_SITEMAP)

    assert (result.published, result.failed, result.errors) == (0, 0, [])
    publish.assert_not_awaited()


@pytest.mark.parametrize(
    ("skipped", "conflict_skipped", "security_blocked"),
    [
        pytest.param(True, False, False, id="already-published"),
        pytest.param(False, True, False, id="existing-file-kept"),
        pytest.param(False, False, True, id="blocked-by-the-gate"),
    ],
)
@pytest.mark.asyncio
async def test_an_entry_the_raw_gate_does_not_write_counts_as_skipped(
    skipped: bool, conflict_skipped: bool, security_blocked: bool
) -> None:
    publish = _publish_mock(written=False, skipped=skipped, conflict_skipped=conflict_skipped, security_blocked=security_blocked)

    result, _ = await _sync_feed(_rss_item("d"), publish=publish)

    assert (result.published, result.skipped, result.failed) == (0, 1, 0)


@pytest.mark.asyncio
async def test_an_entry_that_fails_to_publish_fails_alone() -> None:
    publish = _publish_mock()
    publish.side_effect = [OSError("disk full"), publish.return_value, publish.return_value]

    result, _ = await _sync_feed(_ATOM, publish=publish)

    assert (result.published, result.failed, result.errors) == (2, 1, ["disk full"])
    assert publish.await_count == 3


@pytest.fixture
def origin() -> Iterator[LoopbackOrigin]:
    server = LoopbackOrigin()
    yield server
    server.close()


@pytest.fixture(autouse=True)
def _public_addresses_only(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MYRM_ENABLE_SSRF_SHIELD", "true")
    monkeypatch.delenv("MYRM_ALLOWED_INTERNAL_HOSTS", raising=False)


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "2130706433"])
@pytest.mark.asyncio
async def test_a_feed_on_an_internal_address_is_refused_and_never_requested(origin: LoopbackOrigin, host: str) -> None:
    origin.routes["/feed"] = page(_rss_item("secret"), "application/rss+xml")
    url = origin.url("/feed", host=host)

    result, publish = await _sync_urls([url])

    assert (result.failed, result.published) == (1, 0)
    assert result.errors == [f"{url}: {_UNREACHABLE}"]
    assert origin.hits == []
    publish.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_refused_feed_and_a_dead_one_fail_with_the_same_text(monkeypatch: pytest.MonkeyPatch) -> None:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        dead = f"http://127.0.0.1:{probe.getsockname()[1]}/feed"
    monkeypatch.setenv("MYRM_ALLOWED_INTERNAL_HOSTS", "127.0.0.1")

    allowed_but_dead, _ = await _sync_urls([dead])
    monkeypatch.delenv("MYRM_ALLOWED_INTERNAL_HOSTS")
    refused, _ = await _sync_urls([dead])

    assert [error.split(": ", 1)[1] for error in allowed_but_dead.errors] == [_UNREACHABLE]
    assert [error.split(": ", 1)[1] for error in refused.errors] == [_UNREACHABLE]


@pytest.mark.asyncio
async def test_a_feed_on_a_host_the_operator_allows_is_published(origin: LoopbackOrigin, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MYRM_ALLOWED_INTERNAL_HOSTS", "127.0.0.1")
    origin.routes["/feed"] = page(_rss_item("<p>Hello</p>"), "application/rss+xml")

    result, publish = await _sync_urls([origin.url("/feed")])

    assert (result.published, result.failed) == (1, 0)
    assert "# T\n\nHello\n" in _published_content(publish)


@pytest.mark.asyncio
async def test_a_redirect_to_an_internal_host_is_refused(origin: LoopbackOrigin, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MYRM_ALLOWED_INTERNAL_HOSTS", "127.0.0.1")
    origin.routes["/feed"] = redirect(origin.url("/secret", host="[::ffff:127.0.0.1]"))
    origin.routes["/secret"] = page(_rss_item("secret"))
    url = origin.url("/feed")

    result, _ = await _sync_urls([url])

    assert result.errors == [f"{url}: {_UNREACHABLE}"]
    assert origin.hits == ["/feed"]


@pytest.mark.asyncio
async def test_a_feed_past_the_size_cap_fails_instead_of_publishing_part_of_it(
    origin: LoopbackOrigin, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MYRM_ALLOWED_INTERNAL_HOSTS", "127.0.0.1")
    monkeypatch.setattr(rss, "_MAX_FEED_BYTES", 1024)
    origin.routes["/feed"] = page(_rss_item("x" * 2048), "application/rss+xml")
    url = origin.url("/feed")

    result, publish = await _sync_urls([url])

    assert (result.published, result.failed) == (0, 1)
    assert result.errors == [f"{url}: the response is too large"]
    publish.assert_not_awaited()
