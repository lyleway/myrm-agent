"""Charset auto-detection and normalization for web content.

Provides a tiered charset probe and decoding:
1. HTTP Content-Type Header charset (unless it is the UTF-8 / Windows-1252 default)
2. HTML <meta> tag charset probe (fast regex scan on raw bytes)
3. Strict UTF-8
4. The legacy encoding an undeclared, non-UTF-8 body is identified as, by the file parsers' detector
5. The declared charset (the header's, then the meta tag's; else UTF-8), decoding with replacement characters

[INPUT]
- file_parsers.text_decoding::identify_legacy_encoding (POS: legacy encoding of an undeclared, non-UTF-8 body; imported on first use)

[OUTPUT]
- detect_and_decode_html: (body: bytes, header_encoding: str | None = None, *, partial: bool = False) -> tuple[str, str]
  (``partial``: the body was cut at an arbitrary byte, so its last character may be incomplete)

[POS]
Low-level charset decoder utility. Placed in toolkits/web_fetch for clean separation of concerns.
"""

from __future__ import annotations

import codecs
import re
from typing import Final

_META_CHARSET_RE: Final = re.compile(
    rb"""<meta(?:\s+[^>]*?)?\s+charset\s*=\s*['"]?([a-zA-Z0-9_\-]+)['"]?""",
    re.IGNORECASE,
)
_META_HTTP_EQUIV_RE: Final = re.compile(
    rb"""<meta(?:\s+[^>]*?)?\s+http-equiv\s*=\s*['"]?content-type['"]?(?:\s+[^>]*?)?\s+content\s*=\s*['"][^'"]*?charset\s*=\s*([a-zA-Z0-9_\-]+)['"]?""",
    re.IGNORECASE,
)
_MAX_PROBE_BYTES: Final = 4096
# A server's default charset says nothing about the page, so the page's own declaration comes before it.
_DEFAULT_CHARSETS: Final = frozenset({"utf-8", "cp1252"})


def _normalize_encoding_name(name: str | None) -> str | None:
    if not name:
        return None
    normalized = name.strip().lower().replace("_", "-")
    if normalized in ("gb2312", "gb_2312", "gbk"):
        return "gb18030"
    if normalized in ("utf-8", "utf8"):
        return "utf-8"
    if normalized in ("big5", "big5-hkscs"):
        return "big5"
    if normalized in ("shift-jis", "shift_jis", "sjis"):
        return "shift_jis"
    if normalized in ("euc-jp", "euc_jp"):
        return "euc_jp"
    if normalized in ("euc-kr", "euc_kr"):
        return "euc_kr"
    # Browsers read every Latin-1 and ASCII label as Windows-1252: Latin-1 has no glyphs in 0x80-0x9F, where such
    # pages keep their curly quotes and dashes.
    if normalized in ("iso-8859-1", "latin-1", "latin1", "windows-1252", "cp1252", "us-ascii", "ascii"):
        return "cp1252"
    return normalized


def _known_codec(name: str | None) -> str | None:
    """The normalized name of a charset Python decodes text in, or None: a declaration naming none is ignored.

    The probe decodes one byte: an empty input returns before the codec is looked up, and a bytes-to-bytes codec
    such as rot13 is refused only once there is a byte to decode.
    """
    normalized = _normalize_encoding_name(name)
    if normalized is None:
        return None
    try:
        b"a".decode(normalized, errors="replace")
    except LookupError:
        return None
    return normalized


def probe_meta_charset(body: bytes) -> str | None:
    """Scan the first 4KB of HTML bytes for <meta> charset declaration."""
    if not body:
        return None
    head_bytes = body[:_MAX_PROBE_BYTES]
    match = _META_CHARSET_RE.search(head_bytes)
    if match:
        return _normalize_encoding_name(match.group(1).decode("ascii", errors="ignore"))
    match_equiv = _META_HTTP_EQUIV_RE.search(head_bytes)
    if match_equiv:
        return _normalize_encoding_name(match_equiv.group(1).decode("ascii", errors="ignore"))
    return None


def _decode(body: bytes, encoding: str, *, partial: bool, errors: str = "strict") -> str:
    """Decode ``body``; a ``partial`` body may end inside a character, which is dropped instead of failing the decode.

    Without it a cut body fails every strict attempt on its last half character, and a trial decode that accepts the
    leftover byte by accident (Shift_JIS reads a UTF-8 lead byte as a katakana) turns the whole page into mojibake.
    """
    if not partial:
        return body.decode(encoding, errors)
    return codecs.getincrementaldecoder(encoding)(errors).decode(body)


def _detection_head(body: bytes, *, partial: bool) -> bytes:
    """The bytes the identification reads.

    A body cut at an arbitrary byte is read up to its last ``>`` or newline. Neither is a trail byte of a legacy encoding
    of the supported locales, so the cut lands on a character boundary, and a cut through a character would make the
    identification fail.
    """
    if not partial:
        return body
    end = max(body.rfind(b">"), body.rfind(b"\n")) + 1
    return body[:end] if end else body


def detect_and_decode_html(
    body: bytes, header_encoding: str | None = None, *, partial: bool = False
) -> tuple[str, str]:
    """Tiered charset detection and safe decoding.

    ``partial`` marks a body cut at an arbitrary byte (a size ceiling); its last character may be incomplete.

    Returns:
        tuple of (decoded_text, detected_encoding)
    """
    if not body:
        return "", "utf-8"

    header_codec = _known_codec(header_encoding)

    # 1. A charset the header declares (the UTF-8 and Windows-1252 defaults say nothing about the page)
    if header_codec and header_codec not in _DEFAULT_CHARSETS:
        try:
            return _decode(body, header_codec, partial=partial), header_codec
        except UnicodeDecodeError:
            pass

    # 2. A charset the page declares in its <meta> tag
    meta_codec = _known_codec(probe_meta_charset(body))
    if meta_codec:
        try:
            return _decode(body, meta_codec, partial=partial), meta_codec
        except UnicodeDecodeError:
            pass

    # 3. UTF-8, which nearly every page uses. Strict, so a legacy body is never taken for UTF-8 with replacements.
    try:
        return _decode(body, "utf-8", partial=partial), "utf-8"
    except UnicodeDecodeError:
        pass

    # 4. An undeclared body that is not UTF-8. Imported here: the file parsers are needed only for such a body.
    from myrm_agent_harness.toolkits.file_parsers.text_decoding import identify_legacy_encoding

    identified = identify_legacy_encoding(_detection_head(body, partial=partial))
    if identified is not None:
        return _decode(body, identified, partial=partial, errors="replace"), identified

    # 5. Nothing identified: the declared charset with undecodable bytes replaced, else UTF-8. A server's default
    #    charset yields to the page's own meta declaration.
    declared_header = None if header_codec in _DEFAULT_CHARSETS else header_codec
    fallback = declared_header or meta_codec or header_codec or "utf-8"
    return _decode(body, fallback, partial=partial, errors="replace"), fallback
