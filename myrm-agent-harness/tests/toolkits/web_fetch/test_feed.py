"""A feed document becomes entries whose fields are the feed's own text; whatever else arrives is not a feed.

The documents are written in the shapes real feeds use: RSS 2.0 items, Atom entries (Blogger's link order among them),
RDF items, and a sitemap, which is XML with no entry in it. The parser is handed untrusted text, so the refusals are
pinned as closely as the readings: malformed text, entity declarations and text it cannot encode all end in None.
"""

from __future__ import annotations

import json

import pytest

from myrm_agent_harness.toolkits.web_fetch.processing.feed import Feed, FeedEntry, parse_feed

_RSS = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:dc="http://purl.org/dc/elements/1.1/"><channel><title>Example Blog</title>
  <item><title>First</title><link>https://example.com/p/1</link><guid isPermaLink="false">post-1</guid>
    <description><![CDATA[<p>Hello <b>world</b></p>]]></description><pubDate>Mon, 01 Dec 2026 10:00:00 GMT</pubDate></item>
  <item><title>Second</title><link>https://example.com/p/2</link><dc:date>2026-12-02</dc:date></item>
</channel></rss>"""

_ATOM = """<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom"><title>Atom Blog</title><updated>2026-12-03T00:00:00Z</updated>
  <entry><title>Atom post</title><id>tag:example.com,2026:1</id><link href="https://example.com/a"/>
    <published>2026-12-01T09:00:00Z</published><updated>2026-12-03T00:00:00Z</updated><summary>Short</summary></entry>
</feed>"""

_RDF = """<?xml version="1.0"?>
<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#" xmlns="http://purl.org/rss/1.0/"
    xmlns:dc="http://purl.org/dc/elements/1.1/">
  <channel rdf:about="https://example.com/"><title>RDF Blog</title></channel>
  <item rdf:about="https://example.com/r/1"><title>RDF item</title><link>https://example.com/r/1</link>
    <dc:date>2026-12-04</dc:date></item>
</rdf:RDF>"""

_SITEMAP = """<?xml version="1.0"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"><url><loc>https://example.com/</loc></url></urlset>"""

# Blogger lists the comment feeds, the edit address and the feed's own address before the page itself.
_BLOGGER_LINKS = (
    '<link rel="replies" type="application/atom+xml" href="https://b.example/feeds/1/comments/default"/>'
    '<link rel="replies" type="text/html" href="https://b.example/1.html#comment-form"/>'
    '<link rel="edit" type="application/atom+xml" href="https://b.example/feeds/1/default"/>'
    '<link rel="self" type="application/atom+xml" href="https://b.example/feeds/1/default"/>'
    '<link rel="alternate" type="text/html" href="https://b.example/1.html"/>'
)


def _feed(text: str, *, limit: int | None = None) -> Feed:
    feed = parse_feed(text, limit=limit)
    assert feed is not None
    return feed


def _only_entry(*elements: str) -> FeedEntry:
    """The one entry of an RSS feed whose single item holds ``elements`` (the ``dc`` prefix is declared)."""
    text = f'<rss xmlns:dc="http://purl.org/dc/elements/1.1/"><channel><item>{"".join(elements)}</item></channel></rss>'
    return _feed(text).entries[0]


def test_an_rss_item_is_read_field_by_field_and_its_text_is_left_as_the_feed_wrote_it() -> None:
    feed = _feed(_RSS)

    assert feed.title == "Example Blog"
    assert feed.total == 2
    assert feed.entries[0] == FeedEntry(
        title="First",
        link="https://example.com/p/1",
        guid="post-1",
        published="Mon, 01 Dec 2026 10:00:00 GMT",
        body="<p>Hello <b>world</b></p>",
    )
    # No guid: the link identifies the entry; the date comes from the Dublin Core element.
    assert feed.entries[1] == FeedEntry(
        title="Second", link="https://example.com/p/2", guid="https://example.com/p/2", published="2026-12-02", body=""
    )


def test_an_atom_entry_is_read_with_its_id_and_the_publication_date_before_the_update_date() -> None:
    feed = _feed(_ATOM)

    assert feed.title == "Atom Blog"
    assert feed.entries == (
        FeedEntry(
            title="Atom post",
            link="https://example.com/a",
            guid="tag:example.com,2026:1",
            published="2026-12-01T09:00:00Z",
            body="Short",
        ),
    )


def test_the_title_of_an_rdf_feed_is_its_channels_while_its_items_sit_beside_the_channel() -> None:
    feed = _feed(_RDF)

    assert feed.title == "RDF Blog"
    assert [(entry.title, entry.guid, entry.published) for entry in feed.entries] == [
        ("RDF item", "https://example.com/r/1", "2026-12-04")
    ]


@pytest.mark.parametrize(
    ("elements", "guid"),
    [
        pytest.param("<guid>g</guid><id>i</id><link>https://e.com/l</link><title>t</title>", "g", id="guid"),
        pytest.param("<id>i</id><link>https://e.com/l</link><title>t</title>", "i", id="id"),
        pytest.param("<guid> </guid><link>https://e.com/l</link><title>t</title>", "https://e.com/l", id="blank-guid"),
        pytest.param("<title>t</title>", "t", id="title"),
        pytest.param("<description>d</description>", "(untitled)", id="no-title-either"),
    ],
)
def test_an_entry_is_identified_by_its_guid_then_its_id_then_its_link_then_its_title(elements: str, guid: str) -> None:
    assert _only_entry(elements).guid == guid


def test_an_entry_without_a_title_is_called_untitled() -> None:
    assert _only_entry("<description>d</description>").title == "(untitled)"


@pytest.mark.parametrize(
    ("elements", "body"),
    [
        pytest.param("<description>d</description><summary>s</summary><content>c</content>", "d", id="description"),
        pytest.param("<summary>s</summary><content>c</content>", "s", id="summary"),
        pytest.param("<description> </description><summary>s</summary>", "s", id="blank-description"),
        pytest.param("<content>c</content>", "c", id="content"),
        pytest.param("<title>t</title>", "", id="none"),
    ],
)
def test_the_body_is_the_description_else_the_summary_else_the_content(elements: str, body: str) -> None:
    assert _only_entry(elements).body == body


@pytest.mark.parametrize(
    ("elements", "published"),
    [
        pytest.param(
            "<pubDate>p</pubDate><published>q</published><updated>u</updated><dc:date>d</dc:date>", "p", id="pubdate"
        ),
        pytest.param("<published>q</published><updated>u</updated><dc:date>d</dc:date>", "q", id="published"),
        pytest.param("<updated>u</updated><dc:date>d</dc:date>", "u", id="updated"),
        pytest.param("<dc:date>d</dc:date>", "d", id="date"),
        pytest.param("<title>t</title>", "", id="none"),
    ],
)
def test_the_date_is_the_first_of_pubdate_published_updated_and_date(elements: str, published: str) -> None:
    assert _only_entry(elements).published == published


@pytest.mark.parametrize(
    ("elements", "link"),
    [
        pytest.param(_BLOGGER_LINKS, "https://b.example/1.html", id="blogger-page-after-the-comment-feeds"),
        pytest.param("<link>https://e.com/rss</link>", "https://e.com/rss", id="rss-text-link"),
        pytest.param('<link href="https://e.com/no-rel"/>', "https://e.com/no-rel", id="atom-link-without-rel"),
        pytest.param('<link href="https://e.com/h">text</link>', "https://e.com/h", id="href-before-text"),
        pytest.param(
            '<link rel="self" href="https://e.com/self"/><link rel=" Alternate " href="https://e.com/spelling"/>',
            "https://e.com/spelling",
            id="rel-spelling",
        ),
        pytest.param(
            '<link rel="self" href="https://e.com/self"/><link rel="edit" href="https://e.com/edit"/>',
            "https://e.com/self",
            id="no-alternate-the-first-link-there-is",
        ),
        pytest.param(
            '<link href=" "/><link rel="alternate" href="https://e.com/after-blank"/>',
            "https://e.com/after-blank",
            id="blank-link-skipped",
        ),
        pytest.param("<link/>", "", id="link-without-an-address"),
        pytest.param("<title>t</title>", "", id="no-link"),
    ],
)
def test_the_link_is_the_page_not_the_comment_feed_or_the_edit_address(elements: str, link: str) -> None:
    assert _only_entry(elements).link == link


def test_entries_are_found_at_any_depth_by_their_local_name_whatever_its_case_and_namespace() -> None:
    nested = (
        '<wrapper xmlns:x="urn:example:x"><x:section><x:Entry><x:Title>Nested</x:Title><x:GUID>n-1</x:GUID>'
        "<x:Summary>deep</x:Summary></x:Entry></x:section></wrapper>"
    )

    assert _feed(nested).entries == (FeedEntry(title="Nested", link="", guid="n-1", published="", body="deep"),)


@pytest.mark.parametrize(
    ("limit", "read"),
    [
        pytest.param(None, 5, id="no-limit"),
        pytest.param(2, 2, id="two"),
        pytest.param(0, 0, id="zero"),
        pytest.param(9, 5, id="past-the-end"),
    ],
)
def test_only_the_first_entries_up_to_the_limit_are_read_but_all_of_them_are_counted(
    limit: int | None, read: int
) -> None:
    items = "".join(f"<item><title>t{n}</title></item>" for n in range(5))

    feed = _feed(f"<rss><channel>{items}</channel></rss>", limit=limit)

    assert [entry.title for entry in feed.entries] == [f"t{n}" for n in range(read)]
    assert feed.total == 5


def test_a_document_with_no_entry_is_a_feed_of_none() -> None:
    assert _feed(_SITEMAP) == Feed(title="", entries=(), total=0)


def test_a_document_type_declaration_alone_is_accepted() -> None:
    rss_091 = (
        '<?xml version="1.0"?><!DOCTYPE rss PUBLIC "-//Netscape Communications//DTD RSS 0.91//EN" '
        '"http://my.netscape.com/publish/formats/rss-0.91.dtd"><rss version="0.91"><channel><title>Old</title>'
        "<item><title>Item</title></item></channel></rss>"
    )

    feed = _feed(rss_091)

    assert (feed.title, feed.total) == ("Old", 1)


def test_a_byte_order_mark_does_not_stop_the_parse() -> None:
    assert _feed("\ufeff" + _RSS).total == 2


def test_comments_and_processing_instructions_are_neither_entries_nor_fields() -> None:
    annotated = (
        '<?xml version="1.0"?><?xml-stylesheet type="text/xsl" href="feed.xsl"?><!-- top --><rss version="2.0"><channel>'
        "<title>T</title><!-- between --><item><!-- inside --><title>A</title><?pi data?><guid>g</guid></item></channel></rss>"
    )

    assert _feed(annotated).entries == (FeedEntry(title="A", link="", guid="g", published="", body=""),)


def test_markup_nested_deeper_than_any_feed_is_parsed_without_raising() -> None:
    assert _feed("<a>" * 50_000 + "</a>" * 50_000) == Feed(title="", entries=(), total=0)


@pytest.mark.parametrize(
    "text",
    [
        pytest.param("", id="empty"),
        pytest.param("  \n", id="blank"),
        pytest.param("not markup at all", id="plain-text"),
        pytest.param(json.dumps({"version": "https://jsonfeed.org/version/1.1", "items": []}), id="json-feed"),
        pytest.param(_RSS[:-40], id="truncated"),
        pytest.param("<html><body><p>one<br></body></html>", id="html-that-is-not-well-formed"),
        pytest.param(_RSS.replace("First", "Fir\x00st"), id="nul-character"),
        pytest.param(_RSS.replace("First", "Fir\ud800st"), id="text-that-cannot-be-encoded"),
    ],
)
def test_text_that_is_not_a_well_formed_document_is_not_a_feed(text: str) -> None:
    assert parse_feed(text) is None


@pytest.mark.parametrize(
    "declaration",
    [
        pytest.param('<!ENTITY x "expanded">', id="internal"),
        pytest.param('<!ENTITY x SYSTEM "file:///etc/hostname">', id="external-file"),
        pytest.param('<!ENTITY a "aaaaaaaaaa"><!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;&a;&a;">', id="expansion-bomb"),
    ],
)
def test_a_document_that_declares_an_entity_is_refused_whatever_the_entity_is(declaration: str) -> None:
    text = f'<?xml version="1.0"?><!DOCTYPE rss [{declaration}]><rss><channel><item><title>&x;</title></item></channel></rss>'

    assert parse_feed(text) is None
