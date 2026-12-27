"""FetchEngine L4 remote escalation.

[POS]
Mixin: remote fetch escalation after local L1 HTTP failure.
A remote provider follows redirects on its own servers, so the network blocklist can only be judged on the URL it
reports back; a provider that reports a listed host ends the fetch for every provider, since the redirect chain
belongs to the URL, not to the provider.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from langchain_core.documents import Document

from ..escalation.content_validator import is_valid_escalation_content
from ..fetchers.protocols import FetcherType, FetchResult
from ..fetchers.target_guard import assert_not_blocklisted

if TYPE_CHECKING:
    from ..processing.pipeline import ContentPipeline

logger = logging.getLogger(__name__)


class FetchEngineEscalationMixin:
    if TYPE_CHECKING:
        _network_blocklist: tuple[str, ...]
        _pipeline: ContentPipeline

    async def _try_escalation(self, url: str) -> tuple[Document | None, FetchResult | None]:
        """Try the remote providers bound to the current run after local L1 HTTP failure."""
        from ..escalation.context import get_bound_escalation_providers

        providers = get_bound_escalation_providers()
        if not providers:
            return None, None

        for provider in providers:
            try:
                escalation_result = await provider.fetch_url(url)
            except Exception as exc:
                logger.warning(
                    "Escalation provider %s failed for %s: %s",
                    provider.provider_id,
                    url,
                    exc,
                )
                continue

            if escalation_result is None or not escalation_result.content.strip():
                continue

            valid_content, reject_reason = is_valid_escalation_content(
                escalation_result.content,
                title=escalation_result.title,
            )
            if not valid_content:
                logger.info(
                    "Escalation provider %s content rejected for %s (%s)",
                    provider.provider_id,
                    url,
                    reject_reason,
                )
                continue

            assert_not_blocklisted(escalation_result.url or url, self._network_blocklist)

            doc: Document | None
            if escalation_result.is_markdown:
                doc = Document(
                    page_content=escalation_result.content,
                    metadata={
                        "url": escalation_result.url or url,
                        "title": escalation_result.title,
                        "escalation_provider": provider.provider_id,
                    },
                )
            else:
                remote_fetch = FetchResult(
                    html=escalation_result.content,
                    url=escalation_result.url or url,
                    fetcher_type=FetcherType.HTTP,
                )
                doc = await self._pipeline.aprocess(remote_fetch)
                if doc is None:
                    continue
                doc.metadata["escalation_provider"] = provider.provider_id

            logger.info("Escalation provider %s succeeded for %s", provider.provider_id, url)
            return doc, None

        logger.info("Escalation found no usable content for %s (%d provider(s) tried)", url, len(providers))
        return None, None
