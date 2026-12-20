"""RSS/Atom feed → wiki raw sync.

[INPUT]
- app.services.wiki.source_sync.guarded_fetch (POS: GET of a user-configured address, public addresses only, capped body)
- app.services.wiki.source_sync.publish_helpers (POS: publish_raw wrapper)
- myrm_agent_harness.toolkits.web_fetch.processing.feed::parse_feed (POS: feed text to entries, the one reading of an entry's fields)
- myrm_agent_harness.utils.html_tags::strip_tags (POS: tag stripping linear in the text)

[OUTPUT]
- sync_rss_feeds_to_wiki: pull RSS/Atom entries into wiki raw/

[POS]
Deterministic RSS ingest path for wiki source sync; zero LLM.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from urllib.parse import urlparse

from myrm_agent_harness.toolkits.web_fetch.processing.feed import parse_feed
from myrm_agent_harness.toolkits.wiki import WikiStructure
from myrm_agent_harness.utils.html_tags import strip_tags

from app.services.wiki.source_sync.guarded_fetch import fetch_configured_url
from app.services.wiki.source_sync.publish_helpers import build_frontmatter, publish_source_markdown, sanitize_path_segment
from app.services.wiki.source_sync.schemas import WikiSourceSyncResult

logger = logging.getLogger(__name__)

# Twice the largest public feed measured (a podcast of 5.3 MiB); the parse of a feed this size holds the event loop for
# about 0.2 s.
_MAX_FEED_BYTES = 10 * 1024 * 1024


async def sync_rss_feeds_to_wiki(
    structure: WikiStructure,
    *,
    feed_urls: list[str],
    max_items: int,
    auto_compile: bool,
    compiler_enqueue: object | None,
) -> WikiSourceSyncResult:
    result = WikiSourceSyncResult(source="rss")
    per_feed = max(1, max_items // max(len(feed_urls), 1))
    month = datetime.now(UTC).strftime("%Y-%m")

    for feed_url in feed_urls:
        url = feed_url.strip()
        if not url:
            continue
        if not _is_allowed_feed_url(url):
            result.failed += 1
            result.errors.append(f"invalid feed url: {url}")
            continue
        try:
            entries = await _fetch_feed_entries(url, limit=per_feed)
        except Exception as exc:
            logger.warning("RSS fetch failed for %s: %s", url, exc)
            result.failed += 1
            result.errors.append(f"{url}: {exc}")
            continue

        feed_slug = sanitize_path_segment(urlparse(url).netloc or "feed")
        for entry in entries:
            try:
                relative_path = f"rss/{feed_slug}/{month}/{entry.slug}.md"
                frontmatter = build_frontmatter(
                    source="rss",
                    title=entry.title,
                    external_id=entry.external_id,
                    extra={"feed": url, "link": entry.link},
                )
                content = frontmatter + f"# {entry.title}\n\n{entry.body}\n"
                if entry.link:
                    content += f"\n[Source]({entry.link})\n"
                publish = await publish_source_markdown(
                    structure,
                    relative_path=relative_path,
                    content=content,
                    auto_compile=auto_compile,
                    compiler_enqueue=compiler_enqueue,
                )
                if publish.written:
                    result.published += 1
                elif publish.conflict_skipped or publish.skipped:
                    result.skipped += 1
                else:
                    result.skipped += 1
            except Exception as exc:
                logger.warning("RSS publish failed: %s", exc)
                result.failed += 1
                result.errors.append(str(exc))

    return result


def _is_allowed_feed_url(url: str) -> bool:
    parsed = urlparse(url)
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


class _FeedEntry:
    __slots__ = ("title", "body", "link", "external_id", "slug")

    def __init__(self, *, title: str, body: str, link: str, external_id: str, slug: str) -> None:
        self.title = title
        self.body = body
        self.link = link
        self.external_id = external_id
        self.slug = slug


async def _fetch_feed_entries(url: str, *, limit: int) -> list[_FeedEntry]:
    response = await fetch_configured_url(url, headers={"User-Agent": "MyrmWikiSourceSync/1.0"}, max_bytes=_MAX_FEED_BYTES)
    feed = parse_feed(response.text, limit=limit)
    if feed is None:
        raise ValueError("the response is not a feed")
    return [
        _FeedEntry(
            title=entry.title,
            body=_strip_html(entry.body),
            link=entry.link,
            external_id=entry.guid,
            slug=sanitize_path_segment(entry.guid)[-80:],
        )
        for entry in feed.entries
    ]


def _strip_html(value: str) -> str:
    if not value:
        return ""
    return strip_tags(value, replacement=" ").strip()
