"""The page search without a vector arm takes a page that has any question term and ranks it by BM25.

A search that also queries vectors keeps the every-term match, and a vector arm that fails leaves the text match's pages.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from myrm_agent_harness.toolkits.retriever.embedding.window_policy import EmbedInputTooLargeError
from myrm_agent_harness.toolkits.wiki.core.config import WikiConfig
from myrm_agent_harness.toolkits.wiki.core.structure import WikiStructure
from myrm_agent_harness.toolkits.wiki.retrieval.indexer import WikiIndexer
from myrm_agent_harness.toolkits.wiki.retrieval.tokenizer import MAX_ANY_MATCH_TERMS, tokenize_for_fts

_FILLER = "alpine meadow river stone cloud forest harbor"
_QUESTION = "can you explain how the attention mechanism handles translation of very long sequences"


def _page(body: str, publish_status: str = "published") -> str:
    return f"---\ntype: concept\npublish_status: {publish_status}\n---\n\n## Compiled Truth\n{body}\n"


def _structure(root: Path) -> WikiStructure:
    structure = WikiStructure(root)
    structure.ensure_structure()
    return structure


def _lexical_indexer(root: Path) -> WikiIndexer:
    return WikiIndexer(_structure(root), WikiConfig(enable_hybrid_search=False))


def _hybrid_indexer(root: Path, store: AsyncMock, embedding: AsyncMock) -> WikiIndexer:
    store.collection_exists.return_value = False
    store.search.return_value = []
    embedding.embed.return_value = [0.1, 0.2, 0.3]
    embedding.embed_batch.side_effect = lambda chunks: [[0.1, 0.2, 0.3] for _ in chunks]
    return WikiIndexer(_structure(root), WikiConfig(enable_hybrid_search=True), vector_store=store, embedding=embedding)


async def _names(indexer: WikiIndexer, question: str, limit: int = 10) -> list[str]:
    return [name for name, _score in await indexer.search(question, limit=limit)]


def test_the_every_term_query_quotes_each_term() -> None:
    assert tokenize_for_fts("quantum entanglement") == '"quantum" "entanglement"'


def test_the_any_term_query_joins_the_distinct_terms_with_or() -> None:
    assert tokenize_for_fts("quantum quantum entanglement", match_any=True) == '"quantum" OR "entanglement"'


def test_the_any_term_query_keeps_the_longer_terms_when_the_question_has_more_than_the_cap() -> None:
    short_words = [f"word{chr(97 + number // 26)}{chr(97 + number % 26)}" for number in range(MAX_ANY_MATCH_TERMS)]
    question = " ".join([*short_words, "extraordinarily"])

    terms = tokenize_for_fts(question, match_any=True).split(" OR ")

    assert len(terms) == MAX_ANY_MATCH_TERMS
    assert '"extraordinarily"' in terms


@pytest.mark.asyncio
async def test_a_long_question_finds_the_page_that_carries_only_some_of_its_words(tmp_path: Path) -> None:
    indexer = _lexical_indexer(tmp_path)
    await indexer.upsert("attention", _page("The attention mechanism weighs every token against the others."))
    await indexer.upsert("kitchen", _page("Whisk the eggs and fold in the flour."))

    assert await _names(indexer, _QUESTION) == ["attention"]


@pytest.mark.asyncio
async def test_a_search_with_a_vector_store_but_no_hybrid_search_is_still_the_only_arm(tmp_path: Path) -> None:
    store, embedding = AsyncMock(), AsyncMock()
    indexer = WikiIndexer(
        _structure(tmp_path), WikiConfig(enable_hybrid_search=False), vector_store=store, embedding=embedding
    )
    await indexer.upsert("attention", _page("The attention mechanism weighs every token against the others."))

    assert await _names(indexer, _QUESTION) == ["attention"]
    store.search.assert_not_called()


@pytest.mark.asyncio
async def test_hybrid_search_without_a_vector_store_has_the_text_match_alone(tmp_path: Path) -> None:
    indexer = WikiIndexer(_structure(tmp_path), WikiConfig(enable_hybrid_search=True))
    await indexer.upsert("attention", _page("The attention mechanism weighs every token against the others."))

    assert await _names(indexer, _QUESTION) == ["attention"]


@pytest.mark.asyncio
async def test_the_page_that_carries_more_of_the_question_terms_ranks_first(tmp_path: Path) -> None:
    indexer = _lexical_indexer(tmp_path)
    await indexer.upsert("one-term", _page(f"zinnia {_FILLER} {_FILLER}"))
    await indexer.upsert("three-terms", _page(f"zinnia yarrow xenia {_FILLER}"))
    await indexer.upsert("two-terms", _page(f"zinnia yarrow {_FILLER} {_FILLER[:30]}"))
    for number in range(6):
        await indexer.upsert(f"neutral-{number}", _page(f"{_FILLER} {_FILLER} lorem{number}"))

    assert await _names(indexer, "zinnia yarrow xenia") == ["three-terms", "two-terms", "one-term"]


@pytest.mark.asyncio
async def test_a_rare_question_term_outweighs_a_common_one(tmp_path: Path) -> None:
    indexer = _lexical_indexer(tmp_path)
    for number in range(8):
        await indexer.upsert(f"common-{number}", _page(f"zinnia {_FILLER} lorem{number} {_FILLER[:20]}"))
    await indexer.upsert("rare", _page(f"yarrow {_FILLER} {_FILLER} {_FILLER[:20]}"))
    for number in range(8):
        await indexer.upsert(f"neutral-{number}", _page(f"{_FILLER} {_FILLER} ipsum{number} {_FILLER[:20]}"))

    assert (await _names(indexer, "zinnia yarrow"))[0] == "rare"


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["draft", "blocked"])
async def test_the_any_term_match_never_returns_an_unpublished_page(tmp_path: Path, status: str) -> None:
    indexer = _lexical_indexer(tmp_path)
    await indexer.upsert("published", _page("Kelvin is the base unit of temperature."))
    await indexer.upsert("hidden", _page("Kelvin hidden draft notes.", publish_status=status))

    assert await _names(indexer, "kelvin temperature units and their conversion") == ["published"]


@pytest.mark.asyncio
async def test_a_search_with_a_vector_arm_keeps_the_every_term_match(tmp_path: Path) -> None:
    indexer = _hybrid_indexer(tmp_path, AsyncMock(), AsyncMock())
    await indexer.upsert("attention", _page("The attention mechanism weighs every token against the others."))

    assert await _names(indexer, _QUESTION) == []
    assert await _names(indexer, "attention mechanism") == ["attention"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "failure",
    [
        RuntimeError("vector store down"),
        EmbedInputTooLargeError(token_count=900, limit=512, model="test-embed", parent_key="question"),
    ],
    ids=["store-error", "question-too-long-to-embed"],
)
async def test_a_failing_vector_arm_leaves_the_pages_of_the_text_match(tmp_path: Path, failure: Exception) -> None:
    store, embedding = AsyncMock(), AsyncMock()
    indexer = _hybrid_indexer(tmp_path, store, embedding)
    await indexer.upsert("attention", _page("The attention mechanism weighs every token against the others."))
    embedding.embed.side_effect = failure

    assert await _names(indexer, "attention mechanism") == ["attention"]
