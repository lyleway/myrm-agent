"""Classification of how a page URL moved between two observations of the same tab.

[INPUT]
- urllib.parse::urlparse (POS: URL parsing and normalization)

[OUTPUT]
- UrlChange: the four kinds of move ("path", "query", "hash", "none")
- classify_url_change(): the kind of move between two URLs, with both URLs normalized for display

[POS]
The single judgement of "did the page navigate" for every caller that holds two URLs of one tab: the recovery hint of
``RefNotFoundError`` and the navigation guard of a ``browser_interact`` batch. Self-contained, so ``exceptions.py`` can
import it without a cycle.
"""

from __future__ import annotations

from typing import Literal
from urllib.parse import urlparse

UrlChange = Literal["path", "query", "hash", "none"]


def classify_url_change(last_url: str, current_url: str) -> tuple[UrlChange, str, str]:
    """Classify the move from ``last_url`` to ``current_url``.

    Scheme and host compare case-insensitively and a trailing slash on the path does not count, so a re-render of
    the same page reads as no change.

    Returns:
        ``(change_type, last_normalized, current_normalized)``. ``change_type`` is ``"path"`` (a navigation),
        ``"query"`` (parameters changed), ``"hash"`` (an anchor) or ``"none"`` (the same page).
    """
    if last_url == current_url:
        return ("none", last_url, current_url)

    last = urlparse(last_url)
    curr = urlparse(current_url)

    last_base = f"{last.scheme.lower()}://{last.netloc.lower()}{last.path.rstrip('/') or '/'}"
    curr_base = f"{curr.scheme.lower()}://{curr.netloc.lower()}{curr.path.rstrip('/') or '/'}"

    if last_base != curr_base:
        return ("path", last_base, curr_base)

    if last.query != curr.query:
        last_full = f"{last_base}?{last.query}" if last.query else last_base
        curr_full = f"{curr_base}?{curr.query}" if curr.query else curr_base
        return ("query", last_full, curr_full)

    if last.fragment != curr.fragment:
        return ("hash", last_url, current_url)

    return ("none", last_url, current_url)
