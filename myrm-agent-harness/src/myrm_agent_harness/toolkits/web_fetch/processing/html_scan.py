"""Linear-time scans of raw HTML text.

[INPUT]
- (none)

[OUTPUT]
- extract_title: Text of the first <title> element
- strip_script_and_style(_bytes): The page, as text or as undecoded bytes, without its <script> and <style> blocks
- body_content: The text between the opening <body> tag and the last </body>
- alternate_feed_links: The RSS and Atom addresses the page's <head> declares, absolute, at most three

[POS]
Text scans behind the anti-bot checks, the page title, the feed links and the fetcher's size cut. A fetched page is
untrusted, so each scan visits every character a bounded number of times. The equivalent single regexes
(``<title[^>]*>(.*?)</title>``, ``<script\\b[\\s\\S]*?</script>``) rescan the rest of the page for every opener that is
never closed, which turns a crafted page into minutes of CPU time.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from html import unescape
from html.entities import html5
from urllib.parse import unquote, urljoin, urlsplit

_TITLE_OPEN = re.compile(r"<title", re.IGNORECASE)
_TITLE_CLOSE = re.compile(r"</title>", re.IGNORECASE)
_BODY_OPEN = re.compile(r"<body\b", re.IGNORECASE)
_BODY_CLOSE = re.compile(r"</body>", re.IGNORECASE)

# One opener pattern covers comments and both raw-text elements, so the scan meets them in document order. A ``<script>``
# named inside a style comment, or a ``<style>`` inside a script string, is text there, not a tag; scanning one element
# type at a time would take it for an opener and cut the real content up to the next closer.
_OPENER = re.compile(r"<!--|<(script|style)(?=[\s/>])", re.IGNORECASE)
_CLOSERS = {"script": re.compile(r"</script\s*>", re.IGNORECASE), "style": re.compile(r"</style\s*>", re.IGNORECASE)}
_OPENER_BYTES = re.compile(rb"<!--|<(script|style)(?=[\s/>])", re.IGNORECASE)
_CLOSERS_BYTES = {
    b"script": re.compile(rb"</script\s*>", re.IGNORECASE),
    b"style": re.compile(rb"</style\s*>", re.IGNORECASE),
}

# A feed link sits near the top of the head (on each of 25 measured pages the first one began by character 10,694), so
# the scan reads to the head's end, or to this many characters when the page never closes it, and takes an open tag
# only up to the cap: bounding both keeps a page of unclosed openers cheap.
_FEED_SCAN_CHARS = 65_536
_LINK_TAG_CHARS = 2_048
_MAX_FEED_LINKS = 3
_HEAD_CLOSE = re.compile(r"</head\s*>", re.IGNORECASE)
_LINK_OPEN = re.compile(r"<link(?=[\s/>])", re.IGNORECASE)
# One attribute: its name and, when it has one, its quoted or bare value. A name with no value matches too, so every
# character of a tag is consumed once; a pattern that insists on "=" starts over at each character of a long name. A bare
# value runs to the next white space or ">" and, after its first character, holds "=" and quotes, as in a browser:
# ``href=/feed?format=rss`` is one address.
_ATTRIBUTE = re.compile(r"""([^\s"'<>/=]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'>][^\s>]*)))?""")
# A character reference in an attribute value, decoded as a browser decodes it: ``&name;`` when ``name;`` is in the HTML
# table, and a name the table also lists without its semicolon (``&copy``) only when no letter, digit or "=" follows. So
# ``&section=2`` stays as written, where ``html.unescape`` decodes its ``&sect`` prefix into ``§ion=2``, and
# ``&notit;`` stays too, as no entry is called that. A shorter name never wins over a longer one it begins: what follows
# it would be the letter or digit the longer name continues with.
_REFERENCE = re.compile(
    r"&(?:#[0-9]+;?|#[xX][0-9a-fA-F]+;?|[A-Za-z][A-Za-z0-9]*;|(?:"
    + "|".join(name for name in html5 if not name.endswith(";"))
    + r")(?![A-Za-z0-9=]))"
)
_FEED_TYPES = frozenset({"application/rss+xml", "application/atom+xml"})
# MediaWiki links the edit stream of the whole site from every page of it, and a language names that special page in its
# own words (Special:RecentChanges, Spezial:Letzte_Änderungen, 特別:最近の更新): ``index.php?title=<namespace>:<page>&feed=``
# on the sites that serve it so. It is not a feed of the page.
_SITE_EDIT_STREAM = re.compile(r"special:recentchanges|index\.php\?title=[^&#:]*:[^#]*&feed=", re.IGNORECASE)


def extract_title(html: str) -> str | None:
    """Return the text of the first ``<title>`` element, or None when the page has no closed one."""
    opening = _TITLE_OPEN.search(html)
    if opening is None:
        return None
    tag_end = html.find(">", opening.end())
    if tag_end < 0:
        return None
    closing = _TITLE_CLOSE.search(html, tag_end + 1)
    return None if closing is None else html[tag_end + 1 : closing.start()]


def body_content(html: str) -> str | None:
    """Return the text between the first ``<body ...>`` tag and the last ``</body>``, or None when either is missing."""
    opening = _BODY_OPEN.search(html)
    if opening is None:
        return None
    tag_end = html.find(">", opening.end())
    if tag_end < 0:
        return None
    last_close = -1
    for closing in _BODY_CLOSE.finditer(html, tag_end + 1):
        last_close = closing.start()
    return None if last_close < 0 else html[tag_end + 1 : last_close]


def strip_script_and_style(html: str) -> str:
    """Remove every ``<script>...</script>`` and ``<style>...</style>`` block; comments are left as they are."""
    return "".join(_kept_parts(html, _OPENER, _CLOSERS, "-->"))


def strip_script_and_style_bytes(body: bytes) -> bytes:
    """``strip_script_and_style`` for an undecoded page: the markers are ASCII in every charset a page is served in."""
    return b"".join(_kept_parts(body, _OPENER_BYTES, _CLOSERS_BYTES, b"-->"))


def alternate_feed_links(html: str, base_url: str) -> tuple[str, ...]:
    """The RSS and Atom feeds the page's head declares with ``<link rel="alternate">``: absolute http(s) addresses in
    document order, at most three, relative ones resolved against ``base_url``.

    Left out: an address that is not one http(s) line, and the edit stream of a whole MediaWiki site, whichever language
    names its special page.
    """
    head_end = _HEAD_CLOSE.search(html, 0, _FEED_SCAN_CHARS)
    stop = head_end.start() if head_end is not None else min(len(html), _FEED_SCAN_CHARS)
    feeds: list[str] = []
    for tag in _link_tags(html, stop):
        attributes = _attributes(tag)
        if "alternate" not in attributes.get("rel", "").lower().split():
            continue
        if attributes.get("type", "").split(";", 1)[0].strip().lower() not in _FEED_TYPES:
            continue
        address = _feed_address(attributes.get("href", ""), base_url)
        if address is not None and address not in feeds:
            feeds.append(address)
            if len(feeds) == _MAX_FEED_LINKS:
                break
    return tuple(feeds)


def _kept_parts[S: (str, bytes)](
    html: S,
    opener: re.Pattern[S],
    closers: Mapping[S, re.Pattern[S]],
    comment_end: S,
) -> list[S]:
    """The stretches outside every closed element, in order. Walk the openers front to back; an opener without a
    closer is kept, and the scan never goes back. The callers join the stretches: the empty separator has to be a str
    or a bytes literal, not a value typed by the constrained variable, or a type checker rejects the join."""
    parts: list[S] = []
    kept_from = scan_from = 0
    # A closer absent after one opener is absent after every later one, so each kind is searched for at most once.
    unclosed: set[S | None] = set()
    while (start := opener.search(html, scan_from)) is not None:
        element = start.group(1)
        key = None if element is None else element.lower()
        end = None if key in unclosed else _closing_of(html, start.end(), key, closers, comment_end)
        if end is None:
            unclosed.add(key)
            scan_from = start.end()
            continue
        scan_from = end
        if key is not None:
            parts.append(html[kept_from : start.start()])
            kept_from = end
    parts.append(html[kept_from:])
    return parts


def _closing_of[S: (str, bytes)](
    html: S,
    after: int,
    key: S | None,
    closers: Mapping[S, re.Pattern[S]],
    comment_end: S,
) -> int | None:
    """Where the comment or element opened before ``after`` ends, or None when it never does."""
    if key is None:
        found = html.find(comment_end, after)
        return None if found < 0 else found + len(comment_end)
    closing = closers[key].search(html, after)
    return None if closing is None else closing.end()


def _link_tags(html: str, stop: int) -> Iterator[str]:
    """The text between ``<link`` and ``>`` of each open tag before ``stop``; a tag longer than the cap is skipped.

    The first ``>`` after an opener closes every opener that lies before it, so each stretch of the page is searched for
    its ``>`` once: with the bracket looked up anew for every opener, a page of unclosed openers costs a pass over its
    whole text for each of them.
    """
    bracket = -1
    for opener in _LINK_OPEN.finditer(html, 0, stop):
        start = opener.end()
        if bracket < start:
            bracket = html.find(">", start, stop)
            if bracket < 0:
                return
        if bracket - start <= _LINK_TAG_CHARS:
            yield html[start:bracket]


def _attributes(tag: str) -> dict[str, str]:
    """Attribute name (lowercase) to value for the text of one tag. Of a repeated attribute the first counts, as in a
    browser; a name without a value reads as the empty string."""
    found: dict[str, str] = {}
    for match in _ATTRIBUTE.finditer(tag):
        found.setdefault(match[1].lower(), match[2] or match[3] or match[4] or "")
    return found


def _decode_reference(reference: re.Match[str]) -> str:
    """The character a matched ``_REFERENCE`` stands for; the name of no entry stays as written."""
    text = reference[0]
    return unescape(text) if text[1] == "#" else html5.get(text[1:], text)


def _feed_address(href: str, base_url: str) -> str | None:
    """The absolute http(s) address ``href`` names on the page at ``base_url``, or None when it names none that can be
    read on one line: a space, a line break or an invisible character (bidi controls included) would split or disguise
    it in the list it goes into. ``urljoin`` and ``urlsplit`` raise ValueError on addresses such as ``http://[``."""
    address = _REFERENCE.sub(_decode_reference, href).strip()
    if not address or " " in address or not address.isprintable():
        return None
    try:
        absolute = urljoin(base_url, address)
        parts = urlsplit(absolute)
    except ValueError:
        return None
    if parts.scheme not in {"http", "https"} or not parts.netloc or _SITE_EDIT_STREAM.search(unquote(absolute)):
        return None
    return absolute
