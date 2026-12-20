"""ContentPipeline — Converts HTML into LLM-friendly Documents.

Unified content processing pipeline, decoupled from the Fetcher layer:
regardless of whether HTML comes from curl_cffi or escalation providers,
it passes through the same processing pipeline.

[INPUT]
web_fetch.processing.content_pruning::ContentPruningFilter (POS: Boilerplate / noise pruning)
web_fetch.processing.html_scan::extract_title, alternate_feed_links (POS: Linear-time scans of raw HTML text)
web_fetch.processing.feed::looks_like_feed, parse_feed, format_feed_digest (POS: A feed response as its entry list)
web_fetch.fetchers.protocols::FetchResult (POS: Fetcher protocol types)
web_fetch.processing.markdown_generator::MarkdownGenerator (POS: HTML-to-Markdown conversion)
web_fetch.processing.static_page_gate::pruned_away_the_page (POS: Sufficiency gate for pruned pages)
utils.content_sniff::PayloadKind (POS: Tells text responses from web pages)
utils.text_cleaner::clean_text (POS: Generic text cleaning utility)

[OUTPUT]
ContentPipeline: Transforms raw FetchResult HTML into cleaned, Markdown-formatted Documents; a feed response with
entries becomes its entry list, one line each, and other text responses (plain, markdown, csv, a feed with no entry)
become Documents verbatim
(``process`` synchronously, ``aprocess`` on a dedicated conversion thread)
run_on_conversion_thread: Runs a CPU-bound conversion callable on the dedicated conversion thread while preserving contextvars
SOURCE_TRUNCATED_KEY: Document metadata flag: the source was cut short (``process`` sets it when the fetcher cut the
source at its size ceiling; the binary router sets it when it cuts a parsed text)
FEEDS_KEY: Document metadata of a converted web page: the feed addresses its head declares (absent when none)
PRETTY_JSON_MAX_CHARS: The most characters an indented JSON response may take; a response whose indented text would pass
it, or that nests too deep to be indented lazily, is written compact

[POS]
Content processing pipeline. Sits between the fetcher layer and the consumer layer,
converting raw HTML into clean Markdown Documents with metadata.

"""

from __future__ import annotations

import asyncio
import atexit
import contextvars
import io
import json
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Final

from langchain_core.documents import Document

from myrm_agent_harness.utils.content_sniff import PayloadKind
from myrm_agent_harness.utils.text_cleaner import clean_text

from ..fetchers.protocols import FetchResult
from .content_pruning import ContentPruningFilter
from .feed import DIGEST_ENTRIES, feed_heading, format_feed_digest, looks_like_feed, parse_feed
from .html_scan import alternate_feed_links, extract_title
from .markdown_generator import MarkdownGenerator
from .static_page_gate import pruned_away_the_page

_MIN_CONTENT_LENGTH = 50
_FIT_MARKDOWN_THRESHOLD = 100

# Document metadata flag: the source was cut short (by the fetcher at its size ceiling, or by the binary router at its
# parsed-text cap), so the Document holds only the beginning of it.
SOURCE_TRUNCATED_KEY: Final = "source_truncated"

# Document metadata: the feed addresses the page's head declares, a tuple of at most three absolute http(s) URLs, and no
# key when it declares none. They stay out of the text, which wiki and IMA ingestion store as the page's content.
FEEDS_KEY: Final = "feeds"

# Indenting writes the nesting depth into every line a level opens, so a 20 KB body nested ten thousand levels deep
# becomes 200 million characters. A typical JSON response grows about 2.3 times when indented; the budget is 4 times the
# largest JSON body the fetcher accepts, so only a page built to blow up ever crosses it.
PRETTY_JSON_MAX_CHARS: Final = 8_000_000

# `iterencode` is the pure-Python encoder: it yields the text in pieces, so the budget is judged while the text is
# made and never after it exists, and it nests one generator per level, so it raises RecursionError from about a
# thousand levels, which takes the same way out as the budget.
_PRETTY_JSON_ENCODER = json.JSONEncoder(indent=2, ensure_ascii=False)

# One worker on purpose: conversions stay serial (as they were on the event loop) and a conversion that keeps running
# after its awaiting task was cancelled is the only orphan there can be; futures still queued are dropped unstarted.
_CONVERSION_EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix="web-fetch-convert")
atexit.register(_CONVERSION_EXECUTOR.shutdown, wait=False, cancel_futures=True)


async def run_on_conversion_thread[**P, R](
    fn: Callable[P, R],
    *args: P.args,
    **kwargs: P.kwargs,
) -> R:
    """Run a CPU-bound HTML conversion callable on the dedicated conversion thread.

    Preserves the caller's ``contextvars`` snapshot and keeps conversions off the event loop.
    """
    context = contextvars.copy_context()

    def _invoke() -> R:
        return context.run(fn, *args, **kwargs)

    return await asyncio.get_running_loop().run_in_executor(_CONVERSION_EXECUTOR, _invoke)


def _content_type(fetch_result: FetchResult) -> str:
    return (fetch_result.headers.get("content-type") or fetch_result.headers.get("Content-Type") or "").lower()


def _pretty_json(value: object) -> str | None:
    """``value`` indented, or None when its indented text would pass ``PRETTY_JSON_MAX_CHARS`` or is nested too deep
    to be written piece by piece."""
    text = io.StringIO()
    written = 0
    try:
        for piece in _PRETTY_JSON_ENCODER.iterencode(value):
            written += len(piece)
            if written > PRETTY_JSON_MAX_CHARS:
                return None
            text.write(piece)
    except RecursionError:
        return None
    return text.getvalue()


class ContentPipeline:
    """HTML → filter → Markdown → Document"""

    def __init__(self, *, use_raw_markdown: bool = False):
        self._use_raw_markdown = use_raw_markdown
        self._md_generator = self._create_markdown_generator()

    def _create_markdown_generator(self) -> MarkdownGenerator | None:
        if self._use_raw_markdown:
            return None
        return MarkdownGenerator(content_filter=ContentPruningFilter())

    def _extract_raw_markdown(self, html: str, base_url: str) -> str:
        from .html_to_markdown import HTML2Markdown

        return HTML2Markdown(baseurl=base_url).handle(html).strip()

    def _extract_with_generator(self, fetch_result: FetchResult) -> str:
        assert self._md_generator is not None
        html = fetch_result.html
        result = self._md_generator.generate_markdown(
            input_html=html,
            base_url=fetch_result.url,
            content_filter=self._md_generator.content_filter,
        )

        fit = result.fit_markdown.strip()
        if pruned_away_the_page(
            status_code=fetch_result.status_code, fit_markdown=fit, raw_markdown=result.raw_markdown
        ):
            # What pruning kept leads (it is the part the filter judged to be the content), the page follows whole.
            whole = clean_text(result.raw_markdown)
            return f"{fit}\n\n{whole}" if len(fit) > _FIT_MARKDOWN_THRESHOLD else whole
        if len(fit) > _FIT_MARKDOWN_THRESHOLD:
            return fit
        return ""

    @staticmethod
    def _try_feed_digest(fetch_result: FetchResult) -> Document | None:
        """A feed with entries as its entry list: the page budget would show a window of its XML, and an entry in it
        costs several times the line it needs. What is not a feed, or has no entry, is left to the other readings."""
        text = fetch_result.html.strip()
        if not looks_like_feed(_content_type(fetch_result), text):
            return None
        feed = parse_feed(text, limit=DIGEST_ENTRIES)
        if feed is None or feed.total == 0:
            return None
        return Document(
            page_content=format_feed_digest(feed),
            metadata={"url": fetch_result.url, "title": feed_heading(feed), "description": "Feed digest"},
        )

    def _try_structured_data_bypass(self, fetch_result: FetchResult) -> Document | None:
        content_type = _content_type(fetch_result)
        body_text = fetch_result.html.strip()

        # 1. JSON bypass
        if "application/json" in content_type or (body_text.startswith(("{", "[")) and body_text.endswith(("}", "]"))):
            try:
                value: object = json.loads(body_text)
                formatted_json = _pretty_json(value)
                if formatted_json is None:
                    formatted_json = json.dumps(value, separators=(",", ":"), ensure_ascii=False)
                return Document(
                    page_content=f"```json\n{formatted_json}\n```",
                    metadata={
                        "url": fetch_result.url,
                        "title": f"JSON Data ({fetch_result.url})",
                        "description": "Raw JSON response",
                    },
                )
            except (json.JSONDecodeError, ValueError, RecursionError):
                # Nested past the parser's recursion limit, the body is hostile or broken content, not a program
                # fault: it is not JSON for us, and an error here would cost a whole batch its other pages.
                pass

        # 2. XML / RSS / Atom bypass
        if "application/xml" in content_type or "text/xml" in content_type:
            return Document(
                page_content=f"```xml\n{body_text}\n```",
                metadata={
                    "url": fetch_result.url,
                    "title": f"XML Data ({fetch_result.url})",
                    "description": "Raw XML response",
                },
            )

        return None

    @staticmethod
    def _text_document(fetch_result: FetchResult) -> Document | None:
        text = fetch_result.html.strip()
        if not text:
            return None
        return Document(
            page_content=text,
            metadata={
                "url": fetch_result.url,
                "title": f"Text Data ({fetch_result.url})",
                "description": "Raw text response",
            },
        )

    def process(self, fetch_result: FetchResult) -> Document | None:
        """Converts FetchResult HTML, structured data or a text response into a clean Document.

        A Document built from a source the fetcher cut short carries ``SOURCE_TRUNCATED_KEY``: it holds only the
        beginning of the page, whichever of the paths below produced it.
        """
        document = self._convert(fetch_result)
        if document is not None and fetch_result.source_truncated:
            document.metadata[SOURCE_TRUNCATED_KEY] = True
        return document

    def _convert(self, fetch_result: FetchResult) -> Document | None:
        # Fast path: a feed becomes its entry list, other structured JSON / XML data its formatted text
        for read in (self._try_feed_digest, self._try_structured_data_bypass):
            structured_doc = read(fetch_result)
            if structured_doc is not None:
                return structured_doc

        # Text is already the content: converting it as HTML would drop its line breaks and angle brackets.
        if fetch_result.kind is PayloadKind.TEXT:
            return self._text_document(fetch_result)

        if self._md_generator is None:
            content = self._extract_raw_markdown(fetch_result.html, fetch_result.url)
        else:
            content = self._extract_with_generator(fetch_result)

        if not content or len(content.strip()) < _MIN_CONTENT_LENGTH:
            return None

        title = (extract_title(fetch_result.html) or "").strip()
        metadata: dict[str, str | tuple[str, ...]] = {"url": fetch_result.url, "title": title, "description": ""}
        feeds = alternate_feed_links(fetch_result.html, fetch_result.url)
        if feeds:
            metadata[FEEDS_KEY] = feeds
        return Document(page_content=content, metadata=metadata)

    async def aprocess(self, fetch_result: FetchResult) -> Document | None:
        """Run :meth:`process` on the dedicated conversion thread.

        Conversion is CPU-bound Python. On the event loop it would freeze every other request (streams, parallel
        fetches) for as long as it runs, and the fetch timeout cannot interrupt it there.
        """
        return await run_on_conversion_thread(self.process, fetch_result)
