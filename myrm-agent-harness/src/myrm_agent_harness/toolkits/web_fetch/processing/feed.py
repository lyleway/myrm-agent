"""RSS, Atom and RDF feeds as entries, and as the entry list a reader scans.

[INPUT]
- defusedxml.ElementTree (POS: XML parser that refuses entity declarations, so a feed cannot read files or inflate itself)

[OUTPUT]
- FeedEntry: One entry of a feed, every field the feed's own text, unsanitised
- Feed: A feed's title, its first entries and how many entries it holds
- parse_feed: Feed text to a Feed, or None when the text is not an XML document the parser accepts
- DIGEST_ENTRIES: How many entries of a feed its digest lists
- looks_like_feed: Whether a response is a feed, judged from its declared type and its first element before any parse
- feed_heading: ``Feed: <title>`` on one line, the heading of a digest and the title of its Document
- format_feed_digest: A feed as a heading line and one line per entry

[POS]
The one place a feed document becomes entries, so every reader of feeds takes an entry's title, link, body and identifying
key the same way. The text is untrusted: it is parsed with ``defusedxml`` at its default settings, which refuse entity
declarations and external references but leave a plain ``DOCTYPE`` alone (older RSS feeds carry one), and nothing the
parser raises reaches the caller. The digest is the form in which a feed reaches the model: every entry on one line, so
a cut of the text falls between entries and a line range of a saved copy names whole entries.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from defusedxml import ElementTree as DefusedElementTree

_ENTRY_ELEMENTS = frozenset({"item", "entry"})
_UNTITLED = "(untitled)"
_BODY_ELEMENTS = ("description", "summary", "content")
_DATE_ELEMENTS = ("pubdate", "published", "updated", "date")

# The most entries a digest lists: a feed puts its newest entries first, and the page budget would cut a longer list.
DIGEST_ENTRIES: Final = 200
_TITLE_CHARS = 200
_DATE_CHARS = 40
# A response is judged by how it opens: the prolog of a real feed is a few hundred characters at most.
_SNIFF_CHARS = 2_048
_FEED_ROOTS = frozenset({"rss", "feed", "rdf"})
_FEED_TYPES = ("rss+xml", "atom+xml")
_XML_TYPES = ("application/xml", "text/xml")
# A processing instruction (the XML declaration, a stylesheet) and a comment are matched whole, so an element named
# inside one is not taken for the first element; group 1 is the name of an element. A DOCTYPE needs no pattern: it
# opens with ``<!``, which no element name does.
_MARKUP = re.compile(r"<(?:\?.*?\?>|!--.*?-->|([A-Za-z_][\w.:-]*))", re.DOTALL)


@dataclass(frozen=True, slots=True)
class FeedEntry:
    """One item of an RSS or RDF feed, or one entry of an Atom feed."""

    title: str
    link: str
    # What tells this entry from the others across fetches: the guid, else the Atom id, else the link, else the title.
    guid: str
    published: str
    body: str


@dataclass(frozen=True, slots=True)
class Feed:
    """``entries`` holds at most the first ``limit`` entries asked for; ``total`` counts every entry of the document."""

    title: str
    entries: tuple[FeedEntry, ...]
    total: int


def parse_feed(text: str, *, limit: int | None = None) -> Feed | None:
    """Parse ``text`` as a feed, or return None when it is not an XML document the parser accepts.

    Any well-formed document counts, whatever it describes: a sitemap is a Feed of no entries. Telling a feed from other
    XML is left to the caller.
    """
    try:
        root: ET.Element = DefusedElementTree.fromstring(text)
    except (ET.ParseError, ValueError):
        # ValueError is what defusedxml raises for an entity declaration, and what the parser raises for text it cannot
        # encode; ParseError covers everything that is not well-formed XML, JSON and HTML included.
        return None
    channel = next((child for child in root if _local_name(child.tag) == "channel"), root)
    entries: list[FeedEntry] = []
    total = 0
    for node in root.iter():
        if _local_name(node.tag) not in _ENTRY_ELEMENTS:
            continue
        total += 1
        if limit is None or len(entries) < limit:
            entries.append(_read_entry(node))
    return Feed(title=_child_text(channel, "title"), entries=tuple(entries), total=total)


def _read_entry(node: ET.Element) -> FeedEntry:
    link = _entry_link(node)
    title = _child_text(node, "title") or _UNTITLED
    return FeedEntry(
        title=title,
        link=link,
        guid=_child_text(node, "guid") or _child_text(node, "id") or link or title,
        published=_first_text(node, _DATE_ELEMENTS),
        body=_first_text(node, _BODY_ELEMENTS),
    )


def _local_name(tag: str) -> str:
    """The element's name without its namespace, lower-cased: feeds in the wild differ in both."""
    return tag.rpartition("}")[2].lower()


def _child_text(node: ET.Element, local_name: str) -> str:
    for child in node:
        if _local_name(child.tag) == local_name:
            return (child.text or "").strip()
    return ""


def _first_text(node: ET.Element, local_names: Sequence[str]) -> str:
    for local_name in local_names:
        if text := _child_text(node, local_name):
            return text
    return ""


def _entry_link(node: ET.Element) -> str:
    """The address of the entry's page: the first alternate link (no ``rel`` counts as one), else the first link there is.

    An Atom entry lists its replies, edit and self links beside the page, in no fixed order; Blogger puts the comment
    feed first.
    """
    fallback = ""
    for child in node:
        if _local_name(child.tag) != "link":
            continue
        address = (child.attrib.get("href") or child.text or "").strip()
        if not address:
            continue
        if child.attrib.get("rel", "alternate").strip().lower() == "alternate":
            return address
        fallback = fallback or address
    return fallback


def looks_like_feed(content_type: str, text: str) -> bool:
    """Whether a response is a feed, judged before any parse so that only a response that looks like one pays for it.

    One declared as RSS or Atom is a feed. One declared as plain XML, or not declared at all, is a feed when its first
    element is the root of one. Any other declared type (HTML, JSON, text) keeps the reading its type gets.
    """
    declared = content_type.lower()
    if any(name in declared for name in _FEED_TYPES):
        return True
    if declared and not any(name in declared for name in _XML_TYPES):
        return False
    return _first_element(text) in _FEED_ROOTS


def _first_element(text: str) -> str:
    """The name of the first element of ``text`` in lower case, without its namespace prefix; empty when the first
    characters open none."""
    for markup in _MARKUP.finditer(text, 0, _SNIFF_CHARS):
        if markup[1] is not None:
            return markup[1].rpartition(":")[2].lower()
    return ""


def feed_heading(feed: Feed) -> str:
    """``Feed: <title>``: the first line of a digest and the title of its Document, on one line whatever the feed wrote."""
    return f"Feed: {_one_line(feed.title)[:_TITLE_CHARS] or _UNTITLED}"


def format_feed_digest(feed: Feed) -> str:
    """The feed as a heading line, then one line ``- <title> | <link> | <date>`` per listed entry.

    Every field is on one line, so the lines of the text are the entries. Summaries, bodies and enclosures are left
    out: the entry's link is what to read for them, and a summary on every line would cost the list several times over.
    """
    listed = len(feed.entries)
    count = f"{feed.total} entries" if listed == feed.total else f"showing first {listed} of {feed.total} entries"
    lines = [f"{feed_heading(feed)} | {count}"]
    lines.extend(
        f"- {_one_line(entry.title)[:_TITLE_CHARS]} | {_entry_address(entry)} | {_one_line(entry.published)[:_DATE_CHARS]}"
        for entry in feed.entries
    )
    return "\n".join(lines)


def _entry_address(entry: FeedEntry) -> str:
    """The entry's link, else its guid when that is an http(s) address, else nothing."""
    if entry.link:
        return _one_line(entry.link)
    guid = _one_line(entry.guid)
    return guid if guid.lower().startswith(("http://", "https://")) else ""


def _one_line(text: str) -> str:
    """``text`` with every run of white space, line separators included, folded into one space."""
    return " ".join(text.split())
