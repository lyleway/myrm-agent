"""blog-monitoring seed: its feed instructions describe what web_fetch returns.

web_fetch ends the block of a page that declares feeds with a ``Feeds:`` line and delivers a feed as an entry list
without summaries. The skill must start feed discovery from that line and must not ask for fields the list lacks;
the line shapes it documents must be the ones the delivery produces.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from myrm_agent_harness.backends.skills._utils import parse_skill_frontmatter
from myrm_agent_harness.toolkits.web_fetch.processing.feed import Feed, FeedEntry, format_feed_digest

_SKILL_NAME = "blog-monitoring"
_SKILL_FILE = Path(__file__).resolve().parents[3] / "assets" / "prebuilt_skills" / _SKILL_NAME / "SKILL.md"
_GUESSED_PATHS = ("site.com/feed", "site.com/rss", "site.com/feed.xml", "site.com/atom.xml", "site.com/index.xml")
_WHOLE_HEADING = "Feed: <title> | <N> entries"
_CUT_HEADING = "Feed: <title> | showing first <n> of <N> entries"
_ENTRY_LINE = "- <title> | <link> | <date>"


def _section(text: str, heading: str) -> str:
    """The text under a ``###`` heading, up to the next ``##`` or ``###`` heading."""
    match = re.search(rf"^### {re.escape(heading)}\n(.*?)(?=^#{{2,3}} |\Z)", text, re.DOTALL | re.MULTILINE)
    assert match is not None, f"section not found: {heading}"
    return match.group(1)


def _fill(template: str, **values: str) -> str:
    for name, value in values.items():
        template = template.replace(f"<{name}>", value)
    return template


@pytest.fixture(scope="module")
def skill_text() -> str:
    return _SKILL_FILE.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def discovery(skill_text: str) -> str:
    return _section(skill_text, "RSS Feed Discovery")


@pytest.fixture(scope="module")
def reading(skill_text: str) -> str:
    return _section(skill_text, "RSS / Atom feeds (known feed URLs)")


def test_frontmatter_is_valid_and_allows_the_fetch_tool(skill_text: str) -> None:
    frontmatter = parse_skill_frontmatter(skill_text, _SKILL_NAME)

    assert frontmatter.name == _SKILL_NAME
    assert frontmatter.allowed_tools is not None
    assert "web_fetch_tool" in frontmatter.allowed_tools.split()


def test_discovery_starts_from_the_feeds_line_and_keeps_the_guessed_paths_as_fallback(discovery: str) -> None:
    assert "Feeds: <url> | <url>" in discovery
    assert all(path in discovery for path in _GUESSED_PATHS)
    assert discovery.index("Feeds:") < min(discovery.index(path) for path in _GUESSED_PATHS)


def test_reading_documents_the_shapes_the_digest_delivers(reading: str) -> None:
    """The documented templates, filled in, are lines of the real digest, so the text cannot drift from the delivery."""
    entry = FeedEntry(title="Release notes", link="https://a.test/p/1", guid="p1", published="Mon, 01 Dec 2025", body="")
    whole = format_feed_digest(Feed(title="Blog", entries=(entry,), total=1)).splitlines()
    cut = format_feed_digest(Feed(title="Blog", entries=(entry,), total=3)).splitlines()

    assert all(f"`{shape}`" in reading for shape in (_WHOLE_HEADING, _CUT_HEADING, _ENTRY_LINE))
    assert whole[0] == _fill(_WHOLE_HEADING, title="Blog", N="1")
    assert cut[0] == _fill(_CUT_HEADING, title="Blog", n="1", N="3")
    assert whole[1:] == cut[1:] == [_fill(_ENTRY_LINE, title=entry.title, link=entry.link, date=entry.published)]


def test_reading_sends_the_model_to_the_entry_link_for_more_than_the_list_holds(reading: str) -> None:
    assert "fetch its link" in reading
    assert not any(stale in reading for stale in ("<item>", "<entry>", "summary/description"))


def test_no_known_address_table(skill_text: str) -> None:
    assert not any(address in skill_text for address in ("hnrss.org", "reddit.com"))
