"""Full-content delivery plan for web_fetch: one shared budget, one truncation window per long page

[INPUT]
- utils.context_format::format_document_header (POS: Source header shared by every context-formatting path)
- utils.truncation_window::truncation_window, apply_truncation_window, TruncationWindow (POS: Where head+tail truncation cuts)
- core.security.detection.content_boundary::wrap_untrusted (POS: UNTRUSTED_DATA boundary) [lazy]

[OUTPUT]
- FetchedPage: one fetched page (source URL, title, Markdown body, whether its source was cut short)
- ReadRange: omitted lines of the stored copy, labelled with the page they belong to
- FullContentDelivery: the model-visible text, the full text to persist, the omitted-line ranges, the trusted
  notice about pages whose source was cut short, and the trusted guidance for the URLs that failed
- plan_full_content(): split the shared budget fairly, cut each long page, locate the omitted lines, name the
  source-cut pages; the pages carry the numbers the caller gives (the run's source numbers), from 1 when none
- clamp_read_ranges(): drop the ranges a capped stored copy no longer holds
- all_failed_content(): tool result when no URL could be read; its guidance comes from the same table as the
  failure guidance of a delivery with pages
- MAX_LINE_CHARS: longest line kept in the stored copy of a cut page

[POS]
Pure layout logic for what web_fetch delivers. Every page gets an equal share of one character budget, a page
shorter than its share keeps all of it, and each longer page is cut head+tail inside its own share, so every page reaches
the model. The text to persist uses the same layout, which makes the line ranges of the omitted parts exact.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import NamedTuple

from myrm_agent_harness.utils.context_format import format_document_header
from myrm_agent_harness.utils.truncation_window import TruncationWindow, apply_truncation_window, truncation_window

MIN_BUDGET_CHARS = 12_000
PER_PAGE_BUDGET_CHARS = 3_000
MAX_BUDGETED_PAGES = 5
# file_read_tool clamps every line at 2,000 chars; staying below keeps each character of a cut page readable.
MAX_LINE_CHARS = 1_900
_WRAP_SEARCH_FRACTION = 0.3
_BLOCK_FRAME_CHARS = 4  # "\n\n" after the header and after the body
_MAX_FAILED_URL_CHARS = 200
_FAILED_LEAD = "[web_fetch]: Could not retrieve content from:"
_SOURCE_CUT_NOTICE = (
    "\n\n[web_fetch]: Size limit reached for {pages}: each of these pages was cut off, so only its beginning was "
    "fetched and everything after that point is missing. Do not conclude that something is absent from a page just "
    "because it is not in the fetched text; look for a narrower source if you need the rest."
)
_BLOCKED_STOP_GUIDANCE = (
    "Access was explicitly blocked by the target site (e.g. HTTP 403/429 or WAF challenge). "
    "Do NOT retry fetching URLs marked (blocked by site) via terminal tools (such as curl), alternate user-agents, proxies, or reader mirrors. "
    "Inform the user that those pages could not be read due to site access restrictions, and answer using available search snippets or suggest an alternative. "
    "Suggest that the user open those pages in their own browser, which may be able to read them, and share the text they need."
)
_NEEDS_LOGIN_GUIDANCE = (
    "Pages marked (sign-in required) lead to a sign-in page, so their content cannot be read without a signed-in session. "
    "Do NOT retry those URLs; tell the user which pages need sign-in and answer from other available sources."
)
_NOT_FOUND_GUIDANCE = (
    "Pages marked (HTTP 404/410 — not found) do not exist (HTTP 404/410). "
    "Do NOT retry those URLs; find a different source or synthesize the final answer from available information."
)
_NEEDS_JS_GUIDANCE = (
    "The target page(s) require client-side JavaScript rendering and could not be read via HTTP. "
    "Please synthesize the answer from available search snippets or ask the user whether to open the page in a browser."
)
_DEFAULT_FAILED_GUIDANCE = (
    "The target page(s) may be unavailable (HTTP 404/403/timeout). "
    "Please synthesize the final answer using search snippets or other available information."
)
# Trusted guidance per classified failure kind, in the order the model reads it. A delivery with pages and an
# all-failed result both take it from this table, so a kind cannot be answered in one and left silent in the other.
_FAILURE_GUIDANCE: tuple[tuple[str, str], ...] = (
    ("blocked", _BLOCKED_STOP_GUIDANCE),
    ("needs_login", _NEEDS_LOGIN_GUIDANCE),
    ("not_found", _NOT_FOUND_GUIDANCE),
    ("needs_javascript", _NEEDS_JS_GUIDANCE),
)
# Fixed trusted labels appended per URL when a failure classification is available (never raw server text).
_FAILURE_KIND_LABELS: dict[str, str] = {
    "blocked": "blocked by site",
    "needs_login": "sign-in required",
    "not_found": "HTTP 404/410 — not found",
    "needs_javascript": "requires JavaScript",
    "error_page": "server error",
}


@dataclass(frozen=True, slots=True)
class FetchedPage:
    url: str
    title: str
    body: str
    # The source was cut short (by the fetcher at its size ceiling, or by the binary router at its parsed-text cap):
    # ``body`` is only the beginning of it.
    source_truncated: bool = False


class ReadRange(NamedTuple):
    """Closed, 1-indexed line range of the stored copy that holds the part of one page the model cannot see."""

    label: str
    first_line: int
    last_line: int


@dataclass(frozen=True, slots=True)
class FullContentDelivery:
    """What to show, what to persist, where the omitted parts sit in it, and the notices that follow the pages."""

    visible_text: str
    stored_text: str | None
    read_ranges: tuple[ReadRange, ...]
    # Trusted guidance naming the pages whose source was cut short; empty when none was.
    source_notice: str = ""
    # Trusted guidance for the failed URLs by the kind they were classified as (blocked: stop retrying, needs login:
    # tell the user, not found: find another source, needs JavaScript: ask before opening a browser); empty when none
    # has guidance.
    failure_notice: str = ""


def plan_full_content(
    pages: Sequence[FetchedPage],
    failed_urls: Sequence[str] = (),
    *,
    indices: Sequence[int] | None = None,
    failure_reasons: Mapping[str, tuple[str, str]] | None = None,
) -> FullContentDelivery:
    """Lay out ``pages`` within one budget; ``stored_text`` is set only when some page had to be cut.

    ``indices`` holds the number each page carries in its header and in its read range (one per page); without it
    the pages are numbered from 1. ``source_notice`` names, by those numbers, the pages whose source was cut short.
    """
    numbers = list(range(1, len(pages) + 1)) if indices is None else list(indices)
    delivery = _layout(pages, failed_urls, numbers, failure_reasons=failure_reasons)
    failure_notice = "".join(
        f"\n\n[web_fetch]: {guidance}" for guidance in _failure_guidance(failed_urls, failure_reasons)
    )
    return replace(delivery, source_notice=_source_cut_notice(pages, numbers), failure_notice=failure_notice)


def _layout(
    pages: Sequence[FetchedPage],
    failed_urls: Sequence[str],
    numbers: Sequence[int],
    *,
    failure_reasons: Mapping[str, tuple[str, str]] | None = None,
) -> FullContentDelivery:
    headers = [
        format_document_header(number, page.url, page.title, include_title=True, include_date=False)
        for number, page in zip(numbers, pages, strict=True)
    ]
    bodies = [page.body for page in pages]
    budget = max(MIN_BUDGET_CHARS, PER_PAGE_BUDGET_CHARS * min(len(pages), MAX_BUDGETED_PAGES))
    failures = _failure_block(failed_urls, failure_reasons=failure_reasons)

    sizes = _block_sizes(headers, bodies)
    if sum(sizes) <= budget:
        return _in_full(headers, bodies, failures)

    # file_read_tool numbers lines after universal-newline translation, so line numbers only match the stored copy
    # once CR and CRLF are LF, in the headers (a page title can hold them) as well as in the bodies.
    headers = [_normalize_newlines(header) for header in headers]
    bodies = [_normalize_newlines(body) for body in bodies]
    sizes = _block_sizes(headers, bodies)
    if sum(sizes) <= budget:
        return _in_full(headers, bodies, failures)

    shares = _fair_shares(sizes, budget)
    bodies = [
        _soft_wrap(body) if size > share else body for body, size, share in zip(bodies, sizes, shares, strict=True)
    ]
    first_body_lines = _first_body_lines(headers, bodies)

    visible_bodies = list(bodies)
    ranges: list[ReadRange] = []
    for index, (header, body, size, share) in enumerate(zip(headers, bodies, sizes, shares, strict=True)):
        if size <= share:
            continue
        window = truncation_window(body, share - len(header) - _BLOCK_FRAME_CHARS)
        if window is None or window.head_end >= window.tail_start:
            continue
        omitted = _omitted_lines(body, window, first_body_lines[index])
        if omitted is None:
            continue
        visible_bodies[index] = apply_truncation_window(body, window)
        ranges.append(ReadRange(f"【{numbers[index]}】", *omitted))

    if not ranges:
        return _in_full(headers, bodies, failures)

    stored_text = _join_blocks(headers, bodies)
    return FullContentDelivery(
        visible_text=_join_blocks(headers, visible_bodies) + failures,
        stored_text=stored_text,
        read_ranges=tuple(ranges),
    )


def clamp_read_ranges(ranges: Sequence[ReadRange], total_lines: int) -> list[ReadRange]:
    """Keep the ranges that start inside a stored copy of ``total_lines`` lines, ending them at its last line."""
    return [r._replace(last_line=min(r.last_line, total_lines)) for r in ranges if r.first_line <= total_lines]


def all_failed_content(
    failed_urls: Sequence[str],
    *,
    failure_reasons: Mapping[str, tuple[str, str]] | None = None,
) -> str:
    """Tool result when no URL could be read; the URL list sits inside the untrusted boundary, the guidance outside."""
    from myrm_agent_harness.core.security.detection.content_boundary import wrap_untrusted

    guidance_parts = _failure_guidance(failed_urls, failure_reasons) or [_DEFAULT_FAILED_GUIDANCE]

    return (
        "[web_fetch]: Could not retrieve content from the requested URL(s):\n"
        f"{wrap_untrusted(_failure_listing(failed_urls, failure_reasons=failure_reasons), source='web_fetch')}\n"
        f"{'\n'.join(guidance_parts)}"
    )


def _in_full(headers: Sequence[str], bodies: Sequence[str], failures: str) -> FullContentDelivery:
    return FullContentDelivery(visible_text=_join_blocks(headers, bodies) + failures, stored_text=None, read_ranges=())


def _join_blocks(headers: Sequence[str], bodies: Sequence[str]) -> str:
    return "".join(f"{header}\n\n{body}\n\n" for header, body in zip(headers, bodies, strict=True))


def _block_sizes(headers: Sequence[str], bodies: Sequence[str]) -> list[int]:
    return [len(header) + len(body) + _BLOCK_FRAME_CHARS for header, body in zip(headers, bodies, strict=True)]


def _fair_shares(sizes: Sequence[int], budget: int) -> list[int]:
    """Max-min fair split: a block below the equal share keeps its full size, the rest split what remains equally."""
    shares = [0] * len(sizes)
    pending = sorted(range(len(sizes)), key=lambda index: sizes[index])
    remaining = budget
    while pending:
        equal = remaining // len(pending)
        smallest = pending[0]
        if sizes[smallest] > equal:
            for index in pending:
                shares[index] = equal
            break
        shares[smallest] = sizes[smallest]
        remaining -= sizes[smallest]
        pending.pop(0)
    return shares


def _first_body_lines(headers: Sequence[str], bodies: Sequence[str]) -> list[int]:
    """1-indexed line of each body's first line within the stored copy (header lines and two frame newlines precede)."""
    first_lines: list[int] = []
    line = 1
    for header, body in zip(headers, bodies, strict=True):
        first_lines.append(line + header.count("\n") + 2)
        line += header.count("\n") + body.count("\n") + _BLOCK_FRAME_CHARS
    return first_lines


def _omitted_lines(body: str, window: TruncationWindow, first_body_line: int) -> tuple[int, int] | None:
    """Closed line range holding every omitted character; a line cut in the middle is included so it can be read whole."""
    first = first_body_line + body.count("\n", 0, window.head_end)
    if body[window.head_end] == "\n":
        first += 1  # the head ends exactly where a line ends
    last = first_body_line + body.count("\n", 0, window.tail_start)
    if body[window.tail_start - 1] == "\n":
        last -= 1  # the tail starts exactly where a line starts
    return (first, last) if first <= last else None


def _normalize_newlines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _soft_wrap(text: str) -> str:
    return "\n".join(_wrap_line(line) for line in text.split("\n"))


def _wrap_line(line: str) -> str:
    """Break a line longer than ``MAX_LINE_CHARS`` at whitespace near the limit, or hard at the limit without any."""
    if len(line) <= MAX_LINE_CHARS:
        return line
    pieces: list[str] = []
    start = 0
    while len(line) - start > MAX_LINE_CHARS:
        end = start + MAX_LINE_CHARS
        floor = start + int(MAX_LINE_CHARS * (1 - _WRAP_SEARCH_FRACTION))
        cut = max(line.rfind(" ", floor, end + 1), line.rfind("\t", floor, end + 1))
        if cut == -1:
            pieces.append(line[start:end])
            start = end
        else:
            pieces.append(line[start:cut])
            start = cut + 1
    pieces.append(line[start:])
    return "\n".join(pieces)


def _failure_guidance(
    failed_urls: Sequence[str],
    failure_reasons: Mapping[str, tuple[str, str]] | None,
) -> list[str]:
    """The guidance of every kind among ``failed_urls`` in table order; empty when no kind with guidance was seen."""
    if not failure_reasons:
        return []
    kinds = {failure_reasons[url][0] for url in failed_urls if url in failure_reasons}
    return [guidance for kind, guidance in _FAILURE_GUIDANCE if kind in kinds]


def _failure_listing(
    urls: Sequence[str],
    *,
    failure_reasons: Mapping[str, tuple[str, str]] | None = None,
) -> str:
    """One ``- <url>`` line per distinct URL; they come from the model or a page, so drop control characters and cap."""
    entries: dict[str, str] = {}
    for raw_url in urls:
        cleaned = ("".join(ch for ch in raw_url if ch.isprintable()))[:_MAX_FAILED_URL_CHARS]
        if not cleaned or cleaned in entries:
            continue
        reason = failure_reasons.get(raw_url) if failure_reasons else None
        label = _FAILURE_KIND_LABELS.get(reason[0]) if reason else None
        entries[cleaned] = f"- {cleaned} ({label})" if label else f"- {cleaned}"
    return "\n".join(entries.values())


def _failure_block(
    failed_urls: Sequence[str],
    *,
    failure_reasons: Mapping[str, tuple[str, str]] | None = None,
) -> str:
    listing = _failure_listing(failed_urls, failure_reasons=failure_reasons)
    return f"{_FAILED_LEAD}\n{listing}\n\n" if listing else ""


def _source_cut_notice(pages: Sequence[FetchedPage], numbers: Sequence[int]) -> str:
    """Name the pages whose source was cut; only page numbers go in, so it may sit outside the untrusted boundary."""
    cut = "".join(f"【{number}】" for number, page in zip(numbers, pages, strict=True) if page.source_truncated)
    return _SOURCE_CUT_NOTICE.format(pages=cut) if cut else ""
