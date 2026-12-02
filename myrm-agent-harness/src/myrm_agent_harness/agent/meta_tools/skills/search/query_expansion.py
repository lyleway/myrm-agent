"""Query Expansion Module

Orchestrates query enhancement through modular components:
- TypoCorrector: Spelling correction
- SynonymExpander: Synonym and multilingual expansion, including the query with every Chinese term translated

[POS]
Adds recall for queries the caller wrote without the "concept/translation/synonym" format.
The expander never rewrites the caller's text: the engine has already spelled out the words inside
identifiers, and versions, URLs and hyphenated names stay with ``preprocess_text``, which sees them as typed.
"""

from __future__ import annotations

import logging

from .synonym_expander import MAX_VARIANTS, SynonymExpander
from .typo_corrector import TypoCorrector

logger = logging.getLogger(__name__)

MULTILINGUAL_FORMAT_DELIMITER = "/"


class QueryExpander:
    """Orchestrates query expansion pipeline

    Coordinates typo correction and synonym expansion.
    Adaptive strategy: skips synonym expansion for multilingual format queries.
    """

    def __init__(self) -> None:
        """Initialize query expansion pipeline"""
        self._typo_corrector = TypoCorrector()
        self._synonym_expander = SynonymExpander()

    def expand(self, query: str) -> list[str]:
        """Expand query through adaptive pipeline

        [INPUT]

        [OUTPUT]
        List of query variations; the first entry is the caller's query unchanged.

        [POS]
        Applies typo correction and conditional synonym expansion.
        Adaptive strategy: skips synonym expansion if query is multilingual format
        (e.g., "火车票/railway/train"), as LLM already provides rich semantic terms.
        Logs each transformation step for observability.
        """
        if not query.strip():
            return [query]

        expanded_queries = [query]

        corrected = self._typo_corrector.correct(query)
        if corrected != query:
            expanded_queries.append(corrected)
            logger.info(" [TypoCorrection] '%s' -> '%s'", query, corrected)

        if MULTILINGUAL_FORMAT_DELIMITER in query:
            logger.info(
                " [AdaptiveExpansion] Multilingual format detected in '%s' -> Skipping synonym expansion "
                "(LLM already provides rich semantic terms)",
                query,
            )
        else:
            before = len(expanded_queries)
            for variation in self._synonym_expander.expand(corrected):
                if variation not in expanded_queries:
                    expanded_queries.append(variation)
            if len(expanded_queries) > before:
                logger.info(
                    " [SynonymExpansion] '%s' -> +%d variations (total: %d)",
                    corrected,
                    len(expanded_queries) - before,
                    len(expanded_queries),
                )

        final_queries = expanded_queries[:MAX_VARIANTS]

        if len(final_queries) > 1:
            logger.info(
                " [QueryExpansion] '%s' -> %d variations: %s",
                query,
                len(final_queries),
                final_queries[:3],
            )

        return final_queries
