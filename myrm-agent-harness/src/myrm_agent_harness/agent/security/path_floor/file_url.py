"""P1 of the path floor: the one spelling a text is read in before anything else is asked of it.

Almost every text is a plain path and is only stripped. A text that starts with ``file:`` is a URL, and every program
that opens one reads it its own way (the WHATWG parser drops tabs and line breaks, a Python reader decodes the escapes
before it splits the path, a Windows reader takes a backslash for a slash), so the same URL can name two files. The
floor therefore accepts one canonical form whose every escape has one meaning, reads it as the path it names, and
refuses every other form instead of rewriting it: a rewrite would silently change what the tool opens.

[INPUT]
- observability.metrics.security_metrics::FloorHit (POS: the closed set of kinds a floor hit is counted under)

[OUTPUT]
- NormalizedText: a text read in the one spelling, and whether it came from a ``file:`` URL
- FileUrlRefusal: the refusal of a ``file:`` URL, with the kind it is counted under
- normalize_path_text(text) -> NormalizedText | FileUrlRefusal

[POS]
First step of the MCP path floor; every candidate text, keyed or not, passes through it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import unquote_to_bytes

from myrm_agent_harness.observability.metrics.security_metrics import FloorHit

__all__ = ("FileUrlRefusal", "NormalizedText", "normalize_path_text")

# What the WHATWG parser removes: leading and trailing C0 controls and spaces, then every tab and line break.
_C0_AND_SPACE = "".join(map(chr, range(0x21)))
_TAB_AND_LINE_BREAKS = str.maketrans("", "", "\t\n\r")

# The scheme as the parser reads it: tabs and line breaks may sit between its letters, nothing else may.
_URL_START = re.compile(r"[\x00-\x20]*f[\t\n\r]*i[\t\n\r]*l[\t\n\r]*e[\t\n\r]*:", re.IGNORECASE)

# The one accepted form: no host or ``localhost``, then an absolute path with no backslash and no control character.
# ``file:////host/share`` (a network share to some readers) fails at the ``(?!/)``.
_CANONICAL = re.compile(r"file:(?://(?:localhost)?)?(/(?!/)[^\\\x00-\x1f]*)", re.IGNORECASE)

# ``file:`` followed by a space: a WHATWG parser keeps the space in the first segment and still applies every later
# ``..`` segment, so ``file: a/../x`` is ``/x``, while a reader that takes the text as a relative path judges ``a/../x``
# inside the workspace. A ``..`` segment after a separator, plain or escaped, is that disagreement.
_DOT_DOT_AFTER_SPACE = re.compile(r"(?:[/\\]|%2f|%5c)(?:\.|%2e){2}(?=$|[/\\?#]|%2f|%5c)", re.IGNORECASE)

# Characters whose reading differs between URL parsers (a query, a fragment, a Windows separator, curl's globbing).
_RESERVED = re.compile(r"[?#\\{}\[\]]")

# A ``%`` that is not a space (``%20``) or the high byte of a UTF-8 sequence (``%80`` to ``%FF``): ``%2f``, ``%5c``,
# ``%2e``, ``%23``, ``%00``, ``%25`` and the controls decode differently, or twice, or into a separator.
_AMBIGUOUS_ESCAPE = re.compile(r"%(?!20|[89a-fA-F][0-9a-fA-F])")

_DRIVE_PATH = re.compile(r"/[A-Za-z]:[\\/]")


@dataclass(frozen=True, slots=True)
class NormalizedText:
    """A text in the one spelling the floor reads."""

    text: str
    from_file_url: bool = False


@dataclass(frozen=True, slots=True)
class FileUrlRefusal:
    """A ``file:`` URL the floor refuses; ``kind`` is what the refusal is counted under, never the text."""

    kind: FloorHit


def normalize_path_text(text: str) -> NormalizedText | FileUrlRefusal:
    """Read *text* in the one spelling: a plain path stripped, a canonical ``file:`` URL as the path it names.

    A text is a URL only when it starts with ``file:`` once the parser's preprocessing is done and no space follows,
    so ``file: README`` and ``see file:///tmp/a`` are prose and stay plain text.
    """
    if _URL_START.match(text) is None:
        return NormalizedText(text.strip())

    processed = text.translate(_TAB_AND_LINE_BREAKS).strip(_C0_AND_SPACE)
    rest = processed[5:]
    if rest[:1].isspace():
        if _DOT_DOT_AFTER_SPACE.search(rest):
            return FileUrlRefusal("file_url_space_dotdot")
        return NormalizedText(text.strip())

    match = _CANONICAL.fullmatch(processed)
    if match is None:
        return FileUrlRefusal("file_url_form")
    path = match.group(1)
    if _RESERVED.search(path):
        return FileUrlRefusal("file_url_reserved_char")
    if _AMBIGUOUS_ESCAPE.search(path):
        return FileUrlRefusal("file_url_escape")
    try:
        decoded = unquote_to_bytes(path).decode("utf-8")
    except ValueError:  # the escapes are not strict UTF-8, or the text holds a lone surrogate
        return FileUrlRefusal("file_url_not_utf8")
    if decoded.strip() != decoded:
        return FileUrlRefusal("file_url_edge_space")
    return NormalizedText(decoded[1:] if _DRIVE_PATH.match(decoded) else decoded, from_file_url=True)
