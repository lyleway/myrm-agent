"""Private-key rules of the redactor: every shape in which a private key reaches a text.

A key is found by what marks it, not by the name of a field, and it is masked whole whatever its length.  Four shapes
carry a marker: an armored block (PEM, and the PGP block, which has the same two marker lines), a PuTTY key file
(``Private-Lines: <n>`` and the lines under it), an age secret key (``AGE-SECRET-KEY-1`` and 58 characters), and the
base64 of a PEM file (what a kubeconfig keeps in ``client-key-data``, or ``base64 key.pem`` prints).  A text that
starts inside an armored block, the ``tail`` of a key file or the end of a long output, shows the last lines of the
body and the end marker; those lines are masked too.  Each shape is one scan of the text, so the cost is linear and no
chunk window of ``bounded_replace`` is involved: no window boundary can cut a key.

An armored block with a header and no end marker is a key that runs to the end of its text, so masking takes everything
behind such a header. A text that ends inside a key and has more put behind it (the notice and the tail of a cut, an
exit code, the other stream) would lose that text with the key; ``close_open_key`` ends the key where the text ends.

[INPUT]
- (none) — standard library only

[OUTPUT]
- ``_redact_private_keys(text)`` — mask every private key of a text, in each of its shapes
- ``_redact_pem_block(block)`` — mask the body of one armored block and keep its two marker lines
- ``close_open_key(head, tail)`` — ``head`` with the armored block it ends inside masked and closed by its end marker

[POS]
Leaf rule module of the redaction domain; ``engine.py`` applies it as one pass of ``redact_sensitive_text``. Whoever cuts
a text or appends to one that may end inside a key calls ``close_open_key`` before the next masking pass.
"""

from __future__ import annotations

import base64
import re
from collections.abc import Iterable, Iterator

_KEY_BODY_MASK = "...redacted..."

# One edit of a text: ``text[start:end]`` becomes the replacement.
_Edit = tuple[int, int, str]


def _redact_pem_block(block: str) -> str:
    """Redact PEM block while preserving header/footer for debugging.

    Example:
        Input:  -----BEGIN RSA PRIVATE KEY-----
                MIIEowIBAAKCAQEA...
                -----END RSA PRIVATE KEY-----
        Output: -----BEGIN RSA PRIVATE KEY-----
                ...redacted...
                -----END RSA PRIVATE KEY-----
    """
    lines = [line for line in block.splitlines() if line.strip()]
    if len(lines) < 2:
        return "***"
    return f"{lines[0]}\n{_KEY_BODY_MASK}\n{lines[-1]}"


def _apply_edits(text: str, edits: Iterable[_Edit]) -> str:
    """``text`` with every edit applied; the edits come in order of position and do not overlap."""
    parts: list[str] = []
    pos = 0
    for start, end, replacement in edits:
        parts += (text[pos:start], replacement)
        pos = end
    if not parts:
        return text
    parts.append(text[pos:])
    return "".join(parts)


# An armored block is found by its two markers, not by one regex over the whole block: such a regex reaches the end
# marker only inside a matching window of ``bounded_replace``, and a text cut inside a key (an error sampled from the
# head of a long output, a window of a log or a file) has the header and the body but no end marker.
_BLOCK_HEADER_RE = re.compile(r"-----BEGIN[A-Z ]*PRIVATE KEY(?: BLOCK)?-----")
_BLOCK_FOOTER_RE = re.compile(r"-----END[A-Z ]*PRIVATE KEY(?: BLOCK)?-----")
# A line of an armored body: base64, or the ``=`` and four characters of the checksum a PGP block ends with.  A YAML
# block keeps its key indented, and a line may end in blanks.
_ARMOR_BODY_LINE_RE = re.compile(r"[ \t]*=?[A-Za-z0-9+/]+={0,2}[ \t]*")

_AGE_MARKER = "AGE-SECRET-KEY-1"
_AGE_KEY_RE = re.compile(_AGE_MARKER + r"[QPZRY9X8GF2TVDW0S3JN54KHCE6MUA7L]{58}")

_PUTTY_MARKER = "Private-Lines:"
_PUTTY_HEADER_RE = re.compile(r"^Private-Lines:[ \t]*(\d{1,4})[ \t]*\r?$", re.MULTILINE)
# A line break and a whole line of base64: a line with anything else on it ends a run of key lines.
_BASE64_LINE_RE = re.compile(r"\r?\n([A-Za-z0-9+/]+={0,2})(?=\r?\n|\Z)")

# ``-----BEGIN`` in base64, which every PEM file starts with, then enough characters to name the key type.
_BASE64_PEM_MARKER = "LS0tLS1CRUdJTi"
_BASE64_PEM_RE = re.compile(_BASE64_PEM_MARKER + r"[A-Za-z0-9+/]{26,}={0,2}")
_BASE64_HEAD_CHARS = 96  # 72 bytes: longer than any ``-----BEGIN ... PRIVATE KEY-----`` line


def _armored_block_edits(text: str) -> Iterator[_Edit]:
    """A key runs from its header to the first end marker behind it and keeps the two marker lines.

    A header with no end marker behind it is a text cut inside the key: everything behind the header is masked, so a
    prose line after a lone header goes too, because a key cut anywhere must show no line of its body.  The scan
    resumes after the block it masked and ends at a header with no end marker, so every marker is read once.
    """
    pos = 0
    while (header := _BLOCK_HEADER_RE.search(text, pos)) is not None:
        footer = _BLOCK_FOOTER_RE.search(text, header.end())
        if footer is None:
            yield header.end(), len(text), f"\n{_KEY_BODY_MASK}"
            return
        yield header.start(), footer.end(), _redact_pem_block(text[header.start() : footer.end()])
        pos = footer.end()


def _tail_edits(text: str) -> Iterator[_Edit]:
    """The body lines above an end marker whose header is not in the text; the marker stays.

    A text that starts inside a key shows the last lines of the body, then the end marker on a line of its own.  The
    lines of base64 (or the checksum line of a PGP block) right above such a marker are that body.  The end marker of
    a block masked above it has the mask above it, which is no base64, so it takes nothing.
    """
    for footer in _BLOCK_FOOTER_RE.finditer(text):
        line_start = text.rfind("\n", 0, footer.start()) + 1
        line_end = text.find("\n", footer.end())
        if text[line_start : len(text) if line_end == -1 else line_end].strip(" \t\r") != footer.group():
            continue
        top = line_start
        while top > 0:
            above = text.rfind("\n", 0, top - 1) + 1
            if _ARMOR_BODY_LINE_RE.fullmatch(text[above : top - 1].removesuffix("\r")) is None:
                break
            top = above
        if top < line_start:
            yield top, line_start, f"{_KEY_BODY_MASK}\n"


# No key is longer than this, so an end marker nearer than this to the start of a text belongs to a key that began
# before the text.
_KEY_REACH = 16_384
# ``_KEY_REACH`` and the length of a marker line: the end of the text a search for the first end marker needs to see.
_FOOTER_SCAN_CHARS = _KEY_REACH + 64


def _last_header(text: str) -> re.Match[str] | None:
    """The last private-key header of ``text``; a ``-----BEGIN`` that opens a certificate or a public key is passed over."""
    end = len(text)
    while (at := text.rfind("-----BEGIN", 0, end)) != -1:
        header = _BLOCK_HEADER_RE.match(text, at)
        if header is not None:
            return header
        end = at
    return None


def _starts_inside_key(text: str) -> bool:
    """Whether ``text`` begins inside an armored block: an end marker within reach and no header before it."""
    footer = _BLOCK_FOOTER_RE.search(text, 0, _FOOTER_SCAN_CHARS)
    return (
        footer is not None and footer.start() <= _KEY_REACH and _BLOCK_HEADER_RE.search(text, 0, footer.start()) is None
    )


def close_open_key(head: str, tail: str = "") -> str:
    """``head`` with the armored block it ends inside masked and closed by an end marker of the header's own kind.

    A header with no end marker behind it is taken for a key that runs to the end of the text, and masking takes
    everything after it. When ``head`` is cut out of a longer text, or something is put behind it (the notice and the
    tail of a cut, an exit code, the other stream), all of that would be masked with the key. The key ends here
    instead: what ``head`` holds of its body is masked and the end marker closes it, so it ends where ``head`` ends.
    A ``tail`` that goes on inside the same key is left alone: masking pairs its end marker with the header across the
    cut and takes the body between them. ``head`` that ends outside a key comes back as it is.
    """
    header = _last_header(head)
    if header is None or _BLOCK_FOOTER_RE.search(head, header.end()) is not None or _starts_inside_key(tail):
        return head
    return f"{head[: header.end()]}\n{_KEY_BODY_MASK}\n{header.group().replace('BEGIN', 'END', 1)}"


def _base64_lines_end(text: str, pos: int, limit: int) -> int:
    """End of the run of whole-base64 lines that follows ``pos``, taking at most ``limit`` lines."""
    for _ in range(limit):
        line = _BASE64_LINE_RE.match(text, pos)
        if line is None:
            break
        pos = line.end()
    return pos


def _putty_key_edits(text: str) -> Iterator[_Edit]:
    """The base64 lines under ``Private-Lines: <n>``: the count bounds the lines taken, and the first line that is
    not base64 ends them, so the ``Private-MAC`` line and whatever follows the key stay."""
    for header in _PUTTY_HEADER_RE.finditer(text):
        end = _base64_lines_end(text, header.end(), int(header.group(1)))
        if end > header.end():
            yield header.end(), end, f"\n{_KEY_BODY_MASK}"


def _is_base64_private_key(run: str) -> bool:
    """Whether the base64 ``run`` decodes to a PEM file of a private key: a certificate or a public key does not."""
    head = run[:_BASE64_HEAD_CHARS]
    try:
        decoded = base64.b64decode(head[: len(head) // 4 * 4])
    except ValueError:
        return False
    return b"PRIVATE KEY" in decoded


def _wrapped_base64_end(text: str, start: int, end: int) -> int:
    """End of a base64 key that the encoder wrapped into lines: lines as wide as the first, then a shorter last one.

    Only a first line that starts a line opens a wrapped dump, and the shorter last line counts only when a full line
    came before it, so the line after a one-line value (a kubeconfig field, a log line) is never taken.
    """
    if start > 0 and text[start - 1] != "\n":
        return end
    width = end - start
    full_lines = 0
    while (line := _BASE64_LINE_RE.match(text, end)) is not None:
        length = len(line.group(1))
        if length == width:
            full_lines += 1
        elif length > width or not full_lines:
            break
        end = line.end()
        if length < width:
            break
    return end


def _base64_key_edits(text: str) -> Iterator[_Edit]:
    """A base64 PEM private key, in one line or wrapped; the whole value becomes the mask."""
    pos = 0
    for run in _BASE64_PEM_RE.finditer(text):
        if run.start() < pos or not _is_base64_private_key(run.group()):
            continue
        pos = _wrapped_base64_end(text, run.start(), run.end())
        yield run.start(), pos, _KEY_BODY_MASK


def _redact_private_keys(text: str) -> str:
    """Mask every private key of ``text``, in each shape and whatever its length.

    Each shape is skipped by one substring test when its marker is absent, so the pass costs next to nothing on the
    text of an ordinary output.
    """
    if "PRIVATE KEY" in text:
        text = _apply_edits(text, _armored_block_edits(text))
        text = _apply_edits(text, _tail_edits(text))
    if _AGE_MARKER in text:
        text = _AGE_KEY_RE.sub(f"AGE-SECRET-KEY-{_KEY_BODY_MASK}", text)
    if _PUTTY_MARKER in text:
        text = _apply_edits(text, _putty_key_edits(text))
    if _BASE64_PEM_MARKER in text:
        text = _apply_edits(text, _base64_key_edits(text))
    return text
