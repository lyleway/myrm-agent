"""Search results processor.

Converts raw SearchResult objects into deduplicated, cleaned LangChain Documents
with URL-key and content-hash-based deduplication. The URL a document shows is the
provider's own; only the dedup key folds spelling variants together.

[INPUT]
web_search.core.common::SearchResult (POS: Unified search result dataclass)
web_search.core.exceptions::ErrorContext, SearchAPIError (POS: Search exception types)
utils.document_utils::enhance_document_content (POS: Document content enhancement)
utils.hash_utils::get_content_hash (POS: Content hashing for deduplication)
utils.text_cleaner::clean_search_snippet (POS: Search snippet cleaning)
utils.url_utils::url_dedup_key, readable_url, extract_domain (POS: URL dedup key, display URL and domain extraction)

[OUTPUT]
search_results_to_documents: Converts SearchResult list to Document list
interleave_search_results_round_robin: Interleaves multi-query search result documents using Round-Robin
combine_search_results_unified: Merges multi-query results with Round-Robin interleaving and two-layer deduplication
apply_domain_diversity_sort: Reorders documents with same-domain decay to improve source diversity

[POS]
Search result post-processor. Sits between raw search API responses and the consumer
layer, handling cleaning, deduplication, domain diversity sorting, and Document construction.

"""

from __future__ import annotations

import logging
from collections import Counter
from collections.abc import Sequence
from typing import TYPE_CHECKING

from myrm_agent_harness.toolkits.web_search.core.common import SearchResult
from myrm_agent_harness.toolkits.web_search.core.exceptions import (
    ErrorContext,
    SearchAPIError,
)
from myrm_agent_harness.utils.document_utils import enhance_document_content
from myrm_agent_harness.utils.hash_utils import get_content_hash
from myrm_agent_harness.utils.text_cleaner import clean_search_snippet
from myrm_agent_harness.utils.url_utils import extract_domain, readable_url, url_dedup_key

if TYPE_CHECKING:
    from langchain_core.documents import Document

logger = logging.getLogger(__name__)


def search_results_to_documents(results: list[SearchResult]) -> list[Document]:
    """Convert SearchResult objects into LangChain Document objects.

    Args:
        results: List of SearchResult from search providers.

    Returns:
        List of Document with cleaned snippet as page_content.
    """
    from langchain_core.documents import Document
    documents = []

    for result in results:
        cleaned_snippet = clean_search_snippet(result.snippet)

        metadata: dict[str, object] = {
            "title": result.title,
            "url": result.url,
            "description": cleaned_snippet,
        }

        if result.date:
            metadata["date"] = result.date
        if result.summary:
            metadata["summary"] = result.summary
        if result.engines:
            metadata["engines"] = result.engines
        if result.site_name:
            metadata["site_name"] = result.site_name
        if result.authority_description:
            metadata["authority_description"] = result.authority_description
        if result.provider:
            metadata["search_provider"] = result.provider

        if result.citations:
            metadata["citations"] = [
                {
                    "url": c.url,
                    "title": c.title,
                    "start_index": c.start_index,
                    "end_index": c.end_index,
                }
                for c in result.citations
            ]

        doc = Document(page_content=cleaned_snippet, metadata=metadata)
        documents.append(doc)

    return documents


def interleave_search_results_round_robin(
    query_docs_list: list[list[Document]],
) -> list[Document]:
    """Interleave search result documents across multiple queries using Round-Robin.

    Ensures balanced representation across all queries rather than letting the
    first query monopolize top ranking positions.

    Args:
        query_docs_list: List of document lists, one per successful query.

    Returns:
        Interleaved list of documents.
    """
    if not query_docs_list:
        return []
    if len(query_docs_list) == 1:
        return list(query_docs_list[0])

    interleaved: list[Document] = []
    max_len = max((len(docs) for docs in query_docs_list), default=0)
    for depth in range(max_len):
        for docs in query_docs_list:
            if depth < len(docs):
                interleaved.append(docs[depth])
    return interleaved


def combine_search_results_unified(
    search_results: Sequence[tuple[str, list[Document], Exception | None]],
) -> tuple[list[dict[str, str]], list[Document]]:
    """Merge multi-query search results with two-layer deduplication.

    Deduplication strategy:
    - Layer 1 (URL arbitration): Same dedup key (spelling variants of one URL) keeps only
      the version with the longest page_content (information density proxy). The kept
      document shows its own URL, with only non-ASCII percent-escapes made readable.
    - Layer 2 (Content hash): Different URLs with identical content_hash (mirror sites)
      keep only the first encountered.

    Args:
        search_results: Raw search results [(query, documents, optional exception), ...]

    Returns:
        (url_metadata_list, deduplicated_documents)
    """
    from langchain_core.documents import Document

    if not search_results:
        return [], []

    # Layer 1: URL dedup key → best candidate (longest content wins)
    url_best: dict[str, tuple[int, Document]] = {}  # dedup key → (content_len, doc)
    # Layer 2: content_hash → first seen URL dedup key (for mirror site dedup)
    content_hash_seen: dict[str, str] = {}  # hash → dedup key

    total_docs = 0
    failed_queries = 0
    zero_result_queries = 0
    valid_query_doc_lists: list[list[Document]] = []

    for query, documents, error in search_results:
        if error is not None:
            failed_queries += 1
            logger.debug(f"Query '{query}' failed: {error}")
            continue

        doc_count = len(documents)
        total_docs += doc_count

        if doc_count == 0:
            zero_result_queries += 1
            continue

        logger.debug(f"Query '{query}' returned {doc_count} documents")
        valid_query_doc_lists.append(documents)

    total_queries = len(search_results)
    successful_queries = total_queries - failed_queries - zero_result_queries

    if total_docs == 0:
        logger.debug(
            f"Document pool: 0 docs "
            f"(queries={total_queries}: success={successful_queries}, empty={zero_result_queries}, failed={failed_queries})"
        )
        raise SearchAPIError(
            "Search API is unavailable: all queries returned 0 results",
            context=ErrorContext(
                metadata={
                    "total_queries": str(total_queries),
                    "successful_queries": str(successful_queries),
                    "zero_result_queries": str(zero_result_queries),
                    "failed_queries": str(failed_queries),
                },
            ),
        )

    # Interleave documents across queries to prevent single-query rank monopolization
    interleaved_docs = interleave_search_results_round_robin(valid_query_doc_lists)

    for doc in interleaved_docs:
        metadata = doc.metadata
        original_url = metadata.get("url", "")
        if not original_url:
            continue

        page_content = doc.page_content

        dedup_key = url_dedup_key(original_url)
        if not dedup_key:
            continue

        content_len = len(page_content)
        content_hash = get_content_hash(page_content, strategy="builtin", use_cache=True)

        # Layer 2: mirror site dedup (different URL, same content)
        existing_key = content_hash_seen.get(content_hash)
        if existing_key is not None and existing_key != dedup_key:
            continue
        content_hash_seen.setdefault(content_hash, dedup_key)

        # Layer 1: URL arbitration (same URL, keep longest content)
        prev = url_best.get(dedup_key)
        if prev is not None and content_len <= prev[0]:
            continue
        url_best[dedup_key] = (content_len, doc)

    # Build final document list preserving insertion order
    unified_docs: list[Document] = []
    url_metadata_list: list[dict[str, str]] = []

    for _content_len, doc in url_best.values():
        shown_url = readable_url(doc.metadata["url"])
        doc.metadata["url"] = shown_url
        enhanced_content = enhance_document_content(doc)

        new_metadata = {
            **doc.metadata,
            "url": shown_url,
        }

        unified_docs.append(Document(page_content=enhanced_content, metadata=new_metadata))
        url_metadata_list.append({"url": shown_url, "title": new_metadata.get("title", "")})

    logger.debug(
        f"Document pool: {total_docs} raw -> {len(unified_docs)} deduplicated "
        f"(queries={total_queries}: success={successful_queries}, empty={zero_result_queries}, failed={failed_queries})"
    )

    return url_metadata_list, unified_docs


def apply_domain_diversity_sort(
    docs: list[Document],
    decay_factor: float = 0.8,
) -> list[Document]:
    """Reorder documents with same-domain decay to improve source diversity.

    Algorithm: For each document, compute decay_score = base_score × decay_factor^(n-1),
    where base_score = 1/(rank+1) preserves original search ranking weight, and n is the
    number of times that domain has appeared. Final ordering is by decay_score descending.

    Args:
        docs: Deduplicated document list (preserving original search order).
        decay_factor: Same-domain decay coefficient. 0.8 means the 2nd doc from the
                      same domain gets ×0.8, 3rd ×0.64, 4th ×0.512, rapidly deprioritized.

    Returns:
        Documents reordered by decay_score descending.
    """
    if len(docs) <= 1:
        return docs

    domain_counter: Counter[str] = Counter()
    scored: list[tuple[float, int, Document]] = []

    for rank, doc in enumerate(docs):
        url = doc.metadata.get("url", "")
        domain = extract_domain(url) if url else ""

        domain_counter[domain] += 1
        n = domain_counter[domain]

        base_score = 1.0 / (rank + 1)
        decay_score = base_score * (decay_factor ** (n - 1))

        scored.append((decay_score, rank, doc))

    scored.sort(key=lambda x: (-x[0], x[1]))

    top_domain = domain_counter.most_common(1)
    if top_domain and top_domain[0][1] > 1:
        logger.info(
            f"Domain diversity: {len(docs)} docs, "
            f"top_domain={top_domain[0][0]}({top_domain[0][1]}), "
            f"unique_domains={len(domain_counter)}"
        )

    return [doc for _, _, doc in scored]
