"""Sign-in wall judged from where a fetch landed.

A site that wants a signed-in reader answers an anonymous request with a redirect to its sign-in page. That page is an
ordinary 200 response, so nothing in the response marks it as a wall, and its form text reaches the model as if it were
the article. The URL does: the request asked for one page and the fetch ended on a sign-in page.

The rule is narrow on purpose. It reads path segments and nothing else, and a segment counts only when it equals a
sign-in word as a whole, so a slug that merely contains the word (``/auth-for-agents``, ``/why-login-pages-fail``) is an
article. It knows no identity-provider hosts and never reads the body: a wall whose sign-in path carries none of these
words is not recognised.

[INPUT]
- (none)

[OUTPUT]
- login_wall_segment: the sign-in word the fetch landed on when the request itself was not for a sign-in page

[POS]
Pure URL judgement with no I/O, independent of the fetchers. The only place the sign-in word list lives.
"""

from __future__ import annotations

from urllib.parse import urlparse

# Whole path segments of a sign-in page. Sign-up words are absent: a registration page is not a wall.
_SIGN_IN_WORDS = frozenset({"login", "log-in", "log_in", "signin", "sign-in", "sign_in", "wp-login"})
# Script suffixes that belong to the page name, not to the word: /login.php is a sign-in page, /login.company is not.
_PAGE_SUFFIXES = frozenset({"php", "html", "htm", "asp", "aspx", "jsp"})


def _sign_in_word(url: str) -> str | None:
    """The sign-in word among the path segments of ``url``, ``None`` when there is none."""
    segments = [segment for segment in urlparse(url).path.lower().split("/") if segment]
    if segments:
        stem, dot, suffix = segments[-1].rpartition(".")
        if dot and suffix in _PAGE_SUFFIXES:
            segments[-1] = stem
    return next((segment for segment in segments if segment in _SIGN_IN_WORDS), None)


def login_wall_segment(requested_url: str, landing_url: str) -> str | None:
    """The sign-in word of ``landing_url`` when the fetch was sent there, ``None`` when it was not.

    A request that already named a sign-in page is not a wall: the caller asked for that page, whatever it landed on.
    """
    if _sign_in_word(requested_url) is not None:
        return None
    return _sign_in_word(landing_url)
