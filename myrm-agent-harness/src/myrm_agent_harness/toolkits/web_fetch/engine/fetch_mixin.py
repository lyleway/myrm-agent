"""FetchEngine network fetch, platform fast-path, and L1 HTTP / L4 escalation.

[INPUT]
web_fetch.extractors.weixin_extractor::extract_weixin_article, has_weixin_js_content, is_weixin_article_url, parse_weixin_article_html (POS: WeChat article fast-path)
web_fetch.extractors.x_extractor::extract_x_post, is_x_url (POS: X post fast-path)
web_fetch.extractors.youtube_extractor::extract_youtube_transcript, is_youtube_url (POS: YouTube transcript fast-path)
web_fetch.fetchers.protocols::FetcherType, FetchResult (POS: Fetcher protocol types)
web_fetch.processing.antibot_detector::check_challenge_headers, classify_block (POS: Anti-bot, JS-shell, and error-page classification)
web_fetch.processing.login_wall::login_wall_segment (POS: The sign-in word a redirect landed on)
web_fetch.processing.pipeline::run_on_conversion_thread (POS: Dedicated conversion thread runner)
web_fetch.engine.types::DEGRADABLE_4XX (POS: Shared engine types and constants)
utils.url_utils::sanitize_url_for_error (POS: A URL shown without its credentials, query and fragment)

[OUTPUT]
FetchEngineFetchMixin: Network fetch, platform fast-path, L1 HTTP with optional L4 escalation mixin

[POS]
Mixin: platform fast-paths (YouTube, WeChat, X) ahead of L1 HTTP fetch + pipeline, and optional L4 remote escalation.
"""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING

from langchain_core.documents import Document

from myrm_agent_harness.utils.content_sniff import PayloadKind
from myrm_agent_harness.utils.url_utils import sanitize_url_for_error

from ..extractors.weixin_extractor import extract_weixin_article, is_weixin_article_url
from ..extractors.x_extractor import extract_x_post, is_x_url
from ..extractors.youtube_extractor import extract_youtube_transcript, is_youtube_url
from ..fetchers.protocols import FetchResult
from ..processing.antibot_detector import check_challenge_headers, classify_block
from ..processing.login_wall import login_wall_segment
from .types import DEGRADABLE_4XX

if TYPE_CHECKING:
    from ..fetchers.http_fetcher import HttpFetcher
    from ..processing.pipeline import ContentPipeline
    from .types import FailureKind

logger = logging.getLogger(__name__)

# What a 4xx that is not degradable is remembered as; any other status is an error page.
_HTTP_FAILURE_KINDS: dict[int, FailureKind] = {401: "needs_login", 404: "not_found", 410: "not_found"}
# Long enough to show the whole path of a sign-in landing, so a logged hit can be judged afterwards.
_LOGGED_URL_CHARS = 200


class FetchEngineFetchMixin:
    if TYPE_CHECKING:
        _http_fetcher: HttpFetcher
        _pipeline: ContentPipeline
        _crawl_timeout: float
        _youtube_languages: list[str] | None

        def _record_failure_reason(self, url: str, kind: FailureKind, reason: str) -> None: ...

        async def _try_escalation(self, url: str) -> tuple[Document | None, FetchResult | None]: ...

    async def _try_fetch_and_process(
        self,
        url: str,
        *,
        etag: str | None = None,
        last_modified: str | None = None,
        max_parsed_chars: int | None = None,
    ) -> tuple[Document | None, bool, FetchResult | None]:
        """Fetch with HTTP fetcher and process through the pipeline."""
        if etag or last_modified:
            fetch_result: FetchResult | None = await self._http_fetcher.fetch(
                url, etag=etag, last_modified=last_modified
            )
        else:
            fetch_result = await self._http_fetcher.fetch(url)

        if fetch_result is None:
            return None, True, None

        if fetch_result.status_code == 304:
            logger.info(f"HTTP 304 Not Modified: {url}")
            return None, False, fetch_result

        if 400 <= fetch_result.status_code < 500 and fetch_result.status_code not in DEGRADABLE_4XX:
            failure_kind = _HTTP_FAILURE_KINDS.get(fetch_result.status_code, "error_page")
            self._record_failure_reason(url, failure_kind, f"HTTP {fetch_result.status_code}")
            logger.warning(f"HTTP {fetch_result.status_code} not degradable, abort: {url}")
            return None, False, None

        # A redirect to a sign-in page ends the crawl: what is read there is the form, not the page that was asked for,
        # and escalating to a remote fetcher lands on the same wall.
        sign_in_word = login_wall_segment(url, fetch_result.url)
        if sign_in_word is not None:
            self._record_failure_reason(url, "needs_login", f"Redirected to a sign-in page (/{sign_in_word})")
            landing = sanitize_url_for_error(fetch_result.url, max_length=_LOGGED_URL_CHARS)
            logger.info("Sign-in wall [%s]: %s", sign_in_word, landing)
            return None, False, None

        # Files (PDF, Office, images) reach here as raw bytes with empty html, so they are routed to a file parser
        # before any HTML handling.
        if fetch_result.raw_body is not None:
            from ..processing.binary_router import route_binary_content

            doc = await route_binary_content(
                fetch_result.raw_body, fetch_result.headers, url, max_chars=max_parsed_chars
            )
            if doc is not None or fetch_result.status_code < 400:
                return doc, False, fetch_result

        # Text (plain, markdown, csv, feeds, source files) is already the content; the HTML-only checks below
        # (anti-bot body heuristics) would reject it for lacking markup, but protocol WAF headers still apply.
        if fetch_result.kind is PayloadKind.TEXT and fetch_result.status_code < 400:
            challenge_reason = check_challenge_headers(fetch_result.headers)
            if challenge_reason is not None:
                self._record_failure_reason(url, "blocked", challenge_reason)
                logger.warning("Anti-bot detected [blocked] (%s): %s", challenge_reason, url)
                return None, True, None
            return await self._pipeline.aprocess(fetch_result), True, fetch_result

        from ..extractors.weixin_extractor import has_weixin_js_content, parse_weixin_article_html
        from ..processing.pipeline import run_on_conversion_thread

        if is_weixin_article_url(url):
            weixin_doc = await run_on_conversion_thread(parse_weixin_article_html, fetch_result.html, url=url)
            if weixin_doc is not None:
                return weixin_doc, False, fetch_result
            if not has_weixin_js_content(fetch_result.html):
                logger.warning(
                    "Weixin URL missing js_content, skipping generic HTML extraction: %s",
                    url,
                )
                return None, True, fetch_result

        kind, reason = classify_block(fetch_result.status_code, fetch_result.html, headers=fetch_result.headers)
        if kind is not None:
            self._record_failure_reason(url, kind, reason)
            logger.warning("Anti-bot detected [%s] (%s): %s", kind, reason, url)
            return None, True, None

        document = await self._pipeline.aprocess(fetch_result)
        if document is None:
            self._record_failure_reason(url, "needs_javascript", "L1 HTTP returned empty shell")
            logger.warning("L1 HTTP returned empty shell: %s", url)
        return document, True, fetch_result

    async def _crawl_with_degradation(
        self,
        url: str,
        *,
        etag: str | None = None,
        last_modified: str | None = None,
        allow_escalation: bool = True,
        max_parsed_chars: int | None = None,
    ) -> tuple[Document | None, FetchResult | None]:
        """Fetch via L1 HTTP, escalating to optional L4 remote providers when configured."""
        doc, degradable, result = await self._try_fetch_and_process(
            url,
            etag=etag,
            last_modified=last_modified,
            max_parsed_chars=max_parsed_chars,
        )
        if doc:
            return doc, result
        if not degradable:
            if allow_escalation and result is not None and result.kind is PayloadKind.BINARY:
                esc_doc, esc_result = await self._try_escalation(url)
                if esc_doc:
                    return esc_doc, esc_result
            return doc, result

        if allow_escalation:
            esc_doc, esc_result = await self._try_escalation(url)
            if esc_doc:
                return esc_doc, esc_result

        return doc, result

    async def _fetch_from_network(
        self,
        url: str,
        *,
        etag: str | None,
        last_modified: str | None,
        allow_escalation: bool,
        max_parsed_chars: int | None,
    ) -> tuple[Document | None, FetchResult | None]:
        """Fetch ``url`` over the network: the platform fast-path when it has one, then L1 HTTP / optional L4.

        Each stage runs under its own crawl timeout, so a URL whose fast-path misses can take twice the cap.
        ``max_parsed_chars`` only reaches the parser of a PDF or Office file; the other payloads have no such cut.
        """

        async def degrade() -> tuple[Document | None, FetchResult | None]:
            async with asyncio.timeout(self._crawl_timeout):
                return await self._crawl_with_degradation(
                    url,
                    etag=etag,
                    last_modified=last_modified,
                    allow_escalation=allow_escalation,
                    max_parsed_chars=max_parsed_chars,
                )

        proxy_pool = self._http_fetcher._proxy_pool
        if is_youtube_url(url):
            async with asyncio.timeout(self._crawl_timeout):
                doc = await extract_youtube_transcript(
                    url, preferred_languages=self._youtube_languages, proxy_pool=proxy_pool
                )
            return (doc, None) if doc is not None else await degrade()

        if is_weixin_article_url(url):
            async with asyncio.timeout(self._crawl_timeout):
                doc = await extract_weixin_article(url, proxy_pool=proxy_pool)
            if doc is not None:
                logger.info("Weixin article fast-path succeeded: %s", url)
                return doc, None
            logger.info("Weixin article fast-path missed, falling back to HTTP/L4: %s", url)
            doc, fetch_result = await degrade()
            if doc is not None:
                logger.info("Weixin article fallback fetch succeeded: %s", url)
            else:
                logger.warning("Weixin article fetch failed after degradation: %s", url)
            return doc, fetch_result

        if is_x_url(url):
            async with asyncio.timeout(self._crawl_timeout):
                doc = await extract_x_post(url, proxy_pool=proxy_pool)
            if doc is not None:
                logger.info("Twitter/X post fast-path succeeded: %s", url)
                return doc, None
            logger.info("Twitter/X post fast-path missed, degrading to standard fetch: %s", url)

        return await degrade()
