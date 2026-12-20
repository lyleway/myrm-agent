"""The feed links a page's head declares, read by ``alternate_feed_links`` in bounded time even from hostile pages."""

from __future__ import annotations

import random
import time

import pytest

from myrm_agent_harness.toolkits.web_fetch.processing.html_scan import alternate_feed_links

_PAGE_SIZE = 750_000

_FEED_BASE = "https://example.com/blog/post"
_RSS_LINK = '<link rel="alternate" type="application/rss+xml" title="RSS" href="/feed.xml">'
_ATOM_LINK = '<link rel="alternate" type="application/atom+xml" title="Atom" href="https://example.com/atom.xml" />'
_RSS_URL = "https://example.com/feed.xml"
_ATOM_URL = "https://example.com/atom.xml"
# The scan reads the first 65,536 characters of a page, and an open tag up to 2,048 characters long.
_FEED_SCAN_CHARS = 65_536
_FEED_TAG_CHARS = 2_048


def _head_with(*tags: str) -> str:
    return "<!doctype html><html><head><title>T</title>" + "".join(tags) + "</head><body><p>text</p></body></html>"


def _feed_link(href: str, *, rel: str = "alternate", type_: str = "application/rss+xml") -> str:
    return f'<link rel="{rel}" type="{type_}" href="{href}">'


def _link_of_length(length: int) -> str:
    """A feed link whose text between ``<link`` and ``>`` is ``length`` characters long."""
    core = ' rel="alternate" type="application/rss+xml" href="/feed.xml" data-x="'
    return "<link" + core + "x" * (length - len(core) - 1) + '">'


def _page_with_tag_ending_at(index: int, tag: str) -> str:
    """A page whose ``tag`` has its last character at ``index``."""
    opening = "<html><head>"
    return opening + "x" * (index + 1 - len(opening) - len(tag)) + tag


class TestAlternateFeedLinks:
    def test_rss_and_atom_alternates_are_found_in_document_order(self) -> None:
        assert alternate_feed_links(_head_with(_ATOM_LINK, _RSS_LINK), _FEED_BASE) == (_ATOM_URL, _RSS_URL)

    @pytest.mark.parametrize(
        "html",
        [
            "",
            "<p>no head at all</p>",
            _head_with(),
            _head_with('<link rel="stylesheet" href="/site.css">', '<link rel="canonical" href="/post">'),
            _head_with('<link rel="alternate" href="/feed.xml">'),
        ],
    )
    def test_a_page_that_declares_no_feed_gives_an_empty_tuple(self, html: str) -> None:
        assert alternate_feed_links(html, _FEED_BASE) == ()

    @pytest.mark.parametrize(
        ("href", "expected"),
        [
            ("/feed.xml", "https://example.com/feed.xml"),
            ("feed.xml", "https://example.com/blog/feed.xml"),
            ("../feed.xml", "https://example.com/feed.xml"),
            ("?feed=rss2", "https://example.com/blog/post?feed=rss2"),
            ("//cdn.example.org/f.xml", "https://cdn.example.org/f.xml"),
            ("http://example.org/f.xml", "http://example.org/f.xml"),
            ("  /padded.xml\t", "https://example.com/padded.xml"),
            ("/feed?a=1&amp;b=2", "https://example.com/feed?a=1&b=2"),
            ("/feed?a=1&#38;b=2", "https://example.com/feed?a=1&b=2"),
        ],
    )
    def test_an_address_is_made_absolute_and_its_entities_decoded(self, href: str, expected: str) -> None:
        assert alternate_feed_links(_head_with(_feed_link(href)), _FEED_BASE) == (expected,)

    def test_an_uppercase_scheme_is_still_http(self) -> None:
        (link,) = alternate_feed_links(_head_with(_feed_link("HTTP://Example.org/f.xml")), _FEED_BASE)

        assert link.lower() == "http://example.org/f.xml"

    @pytest.mark.parametrize(
        "href",
        [
            "javascript:alert(1)",
            "data:text/plain,hello",
            "mailto:a@example.com",
            "ftp://example.com/f.xml",
            "feed:https://example.com/f.xml",
            "",
            "   ",
            "http:///no-host",
            "http://[",
            "https://exa mple.com/f.xml",
            "/a\nb",
            "/a\x00b",
            "/a\u2028b",
            "/a\u00a0b",
            "/a\u200bb",
            "/\u202efeed.xml",
        ],
    )
    def test_an_address_that_is_not_one_http_page_address_is_dropped(self, href: str) -> None:
        assert alternate_feed_links(_head_with(_feed_link(href), _RSS_LINK), _FEED_BASE) == (_RSS_URL,)

    @pytest.mark.parametrize(
        "href",
        [
            "/w/index.php?title=Special:RecentChanges&amp;feed=atom",
            "/w/index.php?title=Special%3ARecentChanges&amp;feed=atom",
            "/w/index.php?title=special:recentchanges&amp;feed=atom",
            "/wiki/Special:RecentChanges?feed=atom",
            # the special page under the name another language gives it
            "/w/index.php?title=Spezial:Letzte_%C3%84nderungen&amp;feed=atom",
            "/w/index.php?title=Sp%C3%A9cial%3AModifications_r%C3%A9centes&amp;hidebots=1&amp;feed=atom",
            "/w/index.php?title=%E7%89%B9%E5%88%A5:%E6%9C%80%E8%BF%91%E3%81%AE%E6%9B%B4%E6%96%B0&amp;feed=atom",
            "/w/index.php?title=%D0%A1%D0%BB%D1%83%D0%B6%D0%B5%D0%B1%D0%BD%D0%B0%D1%8F:%D0%A1%D0%B2%D0%B5%D0%B6%D0%B8%D0%B5&amp;feed=rss",
        ],
    )
    def test_a_media_wiki_site_edit_stream_is_left_out(self, href: str) -> None:
        page = _head_with(_feed_link(href, type_="application/atom+xml"), _RSS_LINK)

        assert alternate_feed_links(page, _FEED_BASE) == (_RSS_URL,)

    @pytest.mark.parametrize(
        "href",
        [
            "/w/api.php?action=featuredfeed&amp;feed=potd&amp;feedformat=atom",
            "/w/index.php?title=Some_Article&amp;feed=atom",
            "/index.php?option=com_content&amp;view=category&amp;format=feed&amp;type=rss",
            "/blog/special-news/feed.xml",
            "/special:feed.xml",
        ],
    )
    def test_a_feed_that_only_looks_like_the_edit_stream_is_kept(self, href: str) -> None:
        page = _head_with(_feed_link(href, type_="application/atom+xml"))

        assert alternate_feed_links(page, _FEED_BASE) == ("https://example.com" + href.replace("&amp;", "&"),)

    def test_the_same_address_is_listed_once(self) -> None:
        page = _head_with(_RSS_LINK, _feed_link(_RSS_URL, type_="application/atom+xml"), _ATOM_LINK)

        assert alternate_feed_links(page, _FEED_BASE) == (_RSS_URL, _ATOM_URL)

    def test_at_most_three_addresses_are_kept_in_document_order(self) -> None:
        page = _head_with(*(_feed_link(f"/feed{n}.xml") for n in range(5)))

        assert alternate_feed_links(page, _FEED_BASE) == tuple(f"https://example.com/feed{n}.xml" for n in range(3))

    @pytest.mark.parametrize("close", ["</head>", "</HEAD>", "</head >", "</Head\n>"])
    def test_a_link_after_the_head_is_not_taken(self, close: str) -> None:
        page = f"<html><head>{_RSS_LINK}{close}<body>{_ATOM_LINK}</body></html>"

        assert alternate_feed_links(page, _FEED_BASE) == (_RSS_URL,)

    def test_a_page_with_no_head_end_is_read_as_far_as_the_scan_goes(self) -> None:
        assert alternate_feed_links(f"<html><head>{_RSS_LINK}<body>{_ATOM_LINK}", _FEED_BASE) == (_RSS_URL, _ATOM_URL)

    @pytest.mark.parametrize(
        "tag",
        [
            '<LINK REL="ALTERNATE" TYPE="APPLICATION/RSS+XML" HREF="/feed.xml">',
            "<link rel='alternate' type='application/rss+xml' href='/feed.xml'>",
            "<link rel=alternate type=application/rss+xml href=/feed.xml>",
            '<link rel = "alternate"  type = "application/rss+xml"  href = "/feed.xml" >',
            '<link href="/feed.xml" type="application/rss+xml" rel="alternate">',
            '<link\nrel="alternate"\ntype="application/rss+xml"\nhref="/feed.xml"/>',
            '<link title="a b" rel="alternate" hreflang="en" type="application/rss+xml" href="/feed.xml" media="all">',
        ],
    )
    def test_the_attribute_syntax_a_browser_accepts_is_read(self, tag: str) -> None:
        assert alternate_feed_links(_head_with(tag), _FEED_BASE) == (_RSS_URL,)

    @pytest.mark.parametrize("href_first", [False, True], ids=["href-last", "href-first"])
    @pytest.mark.parametrize("href", ["/feed?format=rss", "/feed?a=1&b=2", '/a"b', "/a'b"])
    def test_a_bare_value_ends_only_at_white_space_or_the_bracket(self, href: str, href_first: bool) -> None:
        others = "rel=alternate type=application/rss+xml"
        tag = f"<link href={href} {others}>" if href_first else f"<link {others} href={href}>"

        assert alternate_feed_links(_head_with(tag), _FEED_BASE) == ("https://example.com" + href,)

    def test_a_bare_value_is_judged_whole_by_the_edit_stream_check(self) -> None:
        stream = (
            "<link rel=alternate type=application/atom+xml href=/w/index.php?title=Special:RecentChanges&amp;feed=atom>"
        )

        assert alternate_feed_links(_head_with(stream, _RSS_LINK), _FEED_BASE) == (_RSS_URL,)

    def test_a_quote_that_never_closes_leaves_the_attribute_without_a_value(self) -> None:
        tag = '<link rel="alternate" type="application/rss+xml" href="/feed.xml>'

        assert alternate_feed_links(_head_with(tag), _FEED_BASE) == ()

    @pytest.mark.parametrize(
        ("href", "expected"),
        [
            ("/f?a=1&AMP;b=2", "https://example.com/f?a=1&b=2"),
            ("/f?a=1&#x26;b=2", "https://example.com/f?a=1&b=2"),
            ("/f?a=1&sect;ion", "https://example.com/f?a=1\u00a7ion"),
            ("/f&quot;x", 'https://example.com/f"x'),
            # a name the table also has without its semicolon, with no letter, digit or "=" after it
            ("/f?a=1&copy", "https://example.com/f?a=1\u00a9"),
            ("/f?a=1&amp", "https://example.com/f?a=1&"),
            ("/f?a=1&para", "https://example.com/f?a=1\u00b6"),
            ("/f?a=1&copy&b=2", "https://example.com/f?a=1\u00a9&b=2"),
        ],
    )
    def test_a_character_reference_is_decoded_where_a_browser_decodes_it(self, href: str, expected: str) -> None:
        assert alternate_feed_links(_head_with(_feed_link(href)), _FEED_BASE) == (expected,)

    @pytest.mark.parametrize(
        "href",
        [
            "/f?a=1&section=2",
            "/f?a=1&region=2&timestamp=3&notify=4&para=5",
            "/f?a=1&amp=2",
            "/f?a=1&paras",
            # a name that is not in the table, though a name that is begins it
            "/f?a=1&notit;x",
            "/f?a=1&copyright;",
            "/f?a=1&region;x",
        ],
    )
    def test_a_character_reference_is_left_as_written_where_a_browser_leaves_it(self, href: str) -> None:
        assert alternate_feed_links(_head_with(_feed_link(href)), _FEED_BASE) == ("https://example.com" + href,)

    def test_the_first_of_a_repeated_attribute_counts(self) -> None:
        tag = '<link rel="alternate" type="application/rss+xml" href="/first.xml" href="/second.xml">'

        assert alternate_feed_links(_head_with(tag), _FEED_BASE) == ("https://example.com/first.xml",)

    def test_a_value_that_holds_another_attribute_name_is_not_that_attribute(self) -> None:
        tag = '<link rel="alternate" type="application/rss+xml" title="see href=/wrong.xml" href="/feed.xml">'

        assert alternate_feed_links(_head_with(tag), _FEED_BASE) == (_RSS_URL,)

    @pytest.mark.parametrize(
        ("rel", "taken"),
        [
            ("alternate", True),
            ("ALTERNATE", True),
            ("alternate feed", True),
            ("feed  alternate", True),
            ("stylesheet", False),
            ("notalternate", False),
            ("alternate-x", False),
            ("", False),
        ],
    )
    def test_rel_is_read_as_a_list_of_words(self, rel: str, taken: bool) -> None:
        links = alternate_feed_links(_head_with(_feed_link("/feed.xml", rel=rel)), _FEED_BASE)

        assert links == ((_RSS_URL,) if taken else ())

    @pytest.mark.parametrize(
        ("link_type", "taken"),
        [
            ("application/rss+xml", True),
            ("application/atom+xml", True),
            ("Application/RSS+XML", True),
            (" application/atom+xml ", True),
            ("application/rss+xml; charset=utf-8", True),
            ("application/feed+json", False),
            ("application/json", False),
            ("application/xml", False),
            ("text/html", False),
            ("", False),
        ],
    )
    def test_only_rss_and_atom_types_count(self, link_type: str, taken: bool) -> None:
        links = alternate_feed_links(_head_with(_feed_link("/feed.xml", type_=link_type)), _FEED_BASE)

        assert links == ((_RSS_URL,) if taken else ())

    def test_a_tag_that_ends_inside_the_scanned_text_is_read(self) -> None:
        page = _page_with_tag_ending_at(_FEED_SCAN_CHARS - 1, _RSS_LINK) + "</head>"

        assert alternate_feed_links(page, _FEED_BASE) == (_RSS_URL,)

    def test_a_tag_that_ends_past_the_scanned_text_is_not_read(self) -> None:
        page = _page_with_tag_ending_at(_FEED_SCAN_CHARS, _RSS_LINK) + "</head>"

        assert alternate_feed_links(page, _FEED_BASE) == ()

    @pytest.mark.parametrize(("length", "taken"), [(_FEED_TAG_CHARS, True), (_FEED_TAG_CHARS + 1, False)])
    def test_an_open_tag_longer_than_the_cap_is_not_read(self, length: int, taken: bool) -> None:
        links = alternate_feed_links(_head_with(_link_of_length(length)), _FEED_BASE)

        assert links == ((_RSS_URL,) if taken else ())

    def test_a_tag_over_the_cap_does_not_hide_the_tags_after_it(self) -> None:
        page = _head_with(_link_of_length(3 * _FEED_TAG_CHARS), _ATOM_LINK)

        assert alternate_feed_links(page, _FEED_BASE) == (_ATOM_URL,)

    def test_a_tag_without_its_bracket_hides_nothing_before_it(self) -> None:
        page = "<head>" + _RSS_LINK + '<link rel="alternate" type="application/atom+xml" href="/never-closed'

        assert alternate_feed_links(page, _FEED_BASE) == (_RSS_URL,)

    def test_a_word_that_only_starts_like_link_is_not_a_tag(self) -> None:
        page = _head_with('<linked rel="alternate" type="application/rss+xml" href="/feed.xml">')

        assert alternate_feed_links(page, _FEED_BASE) == ()


class TestAlternateFeedLinksOnRandomMarkup:
    _TOKENS = (
        *("<link ", "<LINK\n", "<link", "<linked ", "rel=", 'rel="alternate"', "rel=alternate", "type=", "href="),
        *('type="application/rss+xml"', "type='application/atom+xml'", 'href="/f"', "href='http://[", "href=//x.y/z"),
        *('"', "'", ">", "<", "/", "=", " ", "\n", "\t", "&amp;", "&#0;", "&#38;", "</head>", "<!--", "-->"),
        *("&", "&amp", "&para", "&notit;", "&#x26", "&section=2"),
        *("javascript:", "http://a.b/c", "Special:RecentChanges", "x"),
    )

    def test_garbage_never_raises_and_gives_a_short_tuple_of_one_line_http_addresses(self) -> None:
        rnd = random.Random(2026)
        for _ in range(20_000):
            html = "".join(rnd.choice(self._TOKENS) for _ in range(rnd.randint(0, 30)))
            links = alternate_feed_links(html, _FEED_BASE)

            assert len(links) <= 3, html
            assert len(set(links)) == len(links), html
            for link in links:
                assert link.lower().startswith(("http://", "https://")), (html, link)
                assert link.isprintable() and " " not in link, (html, link)


@pytest.mark.timeout(10)
class TestFeedScanOnHostilePages:
    """Page-size inputs aimed at a scan that restarts for every opener: each returns in under a second."""

    @pytest.mark.parametrize(
        "page",
        [
            pytest.param("<head>" + "<link " * (_FEED_SCAN_CHARS // 6), id="every-opener-unclosed"),
            pytest.param("<head>" + "<link>" * (_FEED_SCAN_CHARS // 6), id="empty-tags"),
            pytest.param("<head>" + '<link a="' * (_FEED_SCAN_CHARS // 9), id="unclosed-quotes"),
            pytest.param("<head>" + "<link " * (_PAGE_SIZE // 6) + ">", id="one-bracket-for-every-opener"),
            pytest.param("<head>" + ("<link " + "a " * 1_000 + ">") * 32, id="long-tags-of-attribute-names"),
            pytest.param("<head>" + ("<link " + 'a="' * 600 + ">") * 32, id="long-tags-of-quote-openers"),
            pytest.param("<head></head" + " " * _FEED_SCAN_CHARS, id="head-end-that-never-closes"),
            pytest.param("<head>" + "</head" * (_PAGE_SIZE // 6), id="head-end-openers-without-a-bracket"),
        ],
    )
    def test_the_scan_returns_in_under_a_second(self, page: str) -> None:
        started = time.perf_counter()

        links = alternate_feed_links(page, _FEED_BASE)

        assert time.perf_counter() - started < 1.0
        assert links == ()

    @pytest.mark.parametrize(
        "href",
        [
            pytest.param("/index.php?title=" + ":" * 1_900, id="colon-run-after-the-title"),
            pytest.param("/index.php?title=a:" + "&x" * 900, id="parameter-run-without-the-feed-one"),
            pytest.param("/" + "index.php?title=abcde" * 90, id="title-openers-without-a-colon"),
            pytest.param("/" + "index.php?title=a:x" * 100, id="title-openers-with-a-colon"),
        ],
    )
    def test_addresses_made_to_stall_the_edit_stream_check_return_in_under_a_second(self, href: str) -> None:
        page = "<head>" + _feed_link(href) * 30 + "</head>"
        started = time.perf_counter()

        links = alternate_feed_links(page, _FEED_BASE)

        assert time.perf_counter() - started < 1.0
        assert links == ("https://example.com" + href,)

    @pytest.mark.parametrize(
        "href",
        [
            pytest.param("/f?" + "&" * 1_900, id="ampersand-run"),
            pytest.param("/f?" + "&amp" * 470, id="legacy-name-run"),
            pytest.param("/f?" + "&notit;" * 270, id="unknown-name-run"),
            pytest.param("/f?" + "&#38;" * 370, id="numeric-reference-run"),
        ],
    )
    def test_addresses_full_of_character_references_return_in_under_a_second(self, href: str) -> None:
        page = "<head>" + _feed_link(href) * 30 + "</head>"
        started = time.perf_counter()

        links = alternate_feed_links(page, _FEED_BASE)

        assert time.perf_counter() - started < 1.0
        assert len(links) == 1
