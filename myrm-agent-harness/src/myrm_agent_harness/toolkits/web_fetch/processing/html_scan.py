"""Linear-time scans of raw HTML text.

[INPUT]
- (none)

[OUTPUT]
- extract_title: Text of the first <title> element
- strip_script_and_style(_bytes): The page, as text or as undecoded bytes, without its <script> and <style> blocks
- body_content: The text between the opening <body> tag and the last </body>

[POS]
Text scans behind the anti-bot checks, the page title and the fetcher's size cut. A fetched page is untrusted, so each
scan visits every character a bounded number of times. The equivalent single regexes (``<title[^>]*>(.*?)</title>``,
``<script\\b[\\s\\S]*?</script>``) rescan the rest of the page for every opener that is never closed, which turns a
crafted page into minutes of CPU time.
"""

from __future__ import annotations

import re
from collections.abc import Mapping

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
