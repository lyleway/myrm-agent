"""Shared pieces of the RSS wiki source sync tests: a one-entry feed, a mocked publication, a sync over the network.

[INPUT]
- app.services.wiki.source_sync.rss::sync_rss_feeds_to_wiki (POS: the sync the tests drive)

[OUTPUT]
- UNREACHABLE: the one text a refused feed address and a dead one both fail with
- publish_mock / published_content: a publication the raw gate answers as the flags say, and the markdown its last call carried
- sync_urls: sync the feeds at the given addresses over the network, only the publication mocked
- rss_item: a one-entry RSS document whose description is the given text

[POS]
Used by the tests of what the sync reads and publishes (``tests/services/wiki/test_source_sync_rss.py``) and of the address
guard around its fetches (``tests/services/wiki/test_source_sync_rss_network.py``).
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

from app.services.wiki.source_sync.rss import sync_rss_feeds_to_wiki
from app.services.wiki.source_sync.schemas import WikiSourceSyncResult

UNREACHABLE = "the address could not be reached"


def publish_mock(
    *, written: bool = True, skipped: bool = False, conflict_skipped: bool = False, security_blocked: bool = False
) -> AsyncMock:
    """A publication that wrote its file unless the flags say what else the raw gate answered."""
    return AsyncMock(
        return_value=MagicMock(
            written=written, skipped=skipped, conflict_skipped=conflict_skipped, security_blocked=security_blocked
        )
    )


def published_content(publish: AsyncMock) -> str:
    """The markdown the last publication carried."""
    call = publish.await_args
    assert call is not None
    content = call.kwargs["content"]
    assert isinstance(content, str)
    return content


async def sync_urls(feed_urls: list[str]) -> tuple[WikiSourceSyncResult, AsyncMock]:
    """Sync the feeds at ``feed_urls`` over the network; only the publication is mocked."""
    publish = publish_mock()
    with patch("app.services.wiki.source_sync.rss.publish_source_markdown", publish):
        result = await sync_rss_feeds_to_wiki(
            MagicMock(), feed_urls=feed_urls, max_items=5, auto_compile=False, compiler_enqueue=None
        )
    return result, publish


def rss_item(description: str) -> str:
    return (
        '<?xml version="1.0"?><rss version="2.0"><channel><item><title>T</title><guid>g</guid>'
        f"<description><![CDATA[{description}]]></description></item></channel></rss>"
    )
