"""FTS5 tokenization for wiki search: the tokenizer every wiki FTS5 table is created with and the query builder.

[INPUT]
- re (POS: standard library regex)

[OUTPUT]
- FTS_TOKENIZER: tokenizer of every wiki FTS5 table (English words are stemmed when indexed and when queried)
- tokenize_for_fts: Build the FTS5 query with CJK bigram support, matching every term or, with `match_any`, any of at most MAX_ANY_MATCH_TERMS terms
- MAX_ANY_MATCH_TERMS: how many distinct terms an any-match query keeps
- extract_query_terms: Normalized query term set for index routing and claim overlap
- STOP_WORDS: English + Chinese stop words for FTS filtering

[POS]
Tokenization utilities for FTS5 full-text search, including CJK (Chinese/Japanese/Korean)
bigram splitting and multi-language stop word filtering. The table tokenizer and the query
builder live together because a query term is tokenized by the table it is matched against.
"""

from __future__ import annotations

import re

from myrm_agent_harness.toolkits.retriever.cjk_tokenizer import tokenize_cjk_bigram

STOP_WORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "but",
        "by",
        "for",
        "if",
        "in",
        "into",
        "is",
        "it",
        "no",
        "not",
        "of",
        "on",
        "or",
        "such",
        "that",
        "the",
        "their",
        "then",
        "there",
        "these",
        "they",
        "this",
        "to",
        "was",
        "will",
        "with",
        "what",
        "how",
        "why",
        "who",
        "where",
        "when",
        "does",
        "do",
        "did",
        "can",
        "could",
        "should",
        "would",
        "的",
        "了",
        "和",
        "是",
        "就",
        "都",
        "而",
        "及",
        "与",
        "着",
        "或",
        "一个",
        "没有",
        "我们",
        "你们",
        "他们",
        "它",
        "它们",
        "什么",
        "怎么",
        "如何",
        "为什么",
        "谁",
        "在哪",
        "何时",
    }
)

CJK_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf\uF900-\uFAFF]+")

# ``porter`` reduces an English word to its stem and ``tokenize_for_fts`` quotes every query term, so the
# table stems the query term the same way: `transformer` matches a page that says `Transformers`. It leaves
# a CJK token as it is (CJK text is segmented into the ``search_terms`` column before it is indexed).
FTS_TOKENIZER = "porter unicode61 remove_diacritics 1"

# A question can be as long as its writer likes, and an any-term FTS5 query costs time in proportion to the terms it
# keeps, so it keeps this many distinct ones. Chinese text yields about two terms per character (the character and
# the bigram it starts), so 32 keeps a question of 16 characters whole.
MAX_ANY_MATCH_TERMS = 32


def tokenize_for_fts(query: str, *, match_any: bool = False) -> str:
    """Build the FTS5 MATCH expression of ``query`` from its CJK bigrams, unigrams and non-stop words.

    By default a page must contain every term. With ``match_any`` a page needs one term and BM25 ranks the pages
    by how many of the question's terms they carry, a rare term counting for more than a common one, so a long
    question still finds the page its distinctive words name.
    """
    terms = [token for token in tokenize_cjk_bigram(query) if token.strip() and token.lower() not in STOP_WORDS]
    if not match_any:
        return " ".join(f'"{term}"' for term in terms)
    return " OR ".join(f'"{term}"' for term in _most_specific_terms(terms))


def _most_specific_terms(terms: list[str]) -> list[str]:
    """The distinct terms, at most ``MAX_ANY_MATCH_TERMS`` of them, the longer first: a longer term is a rarer one."""
    distinct = list(dict.fromkeys(terms))
    if len(distinct) <= MAX_ANY_MATCH_TERMS:
        return distinct
    return sorted(distinct, key=len, reverse=True)[:MAX_ANY_MATCH_TERMS]


def extract_query_terms(query: str) -> set[str]:
    """Extract normalized terms for index routing and keyword overlap (EN + CJK unigram + bigrams)."""
    tokens = tokenize_cjk_bigram(query)
    terms: set[str] = set()
    for token in tokens:
        term = token.lower().strip()
        if term and term not in STOP_WORDS:
            terms.add(term)
    return terms
