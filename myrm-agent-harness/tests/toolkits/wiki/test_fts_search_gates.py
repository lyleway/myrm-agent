"""The gates of the page search: a draft page gives no truth for context injection, a shared index that predates the
publish table reads as published, a question of stop words never reaches the index, and a vector hit on a directory
sidecar is not a page."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from myrm_agent_harness.toolkits.vector.base import SearchResult, VectorDocument
from myrm_agent_harness.toolkits.wiki.core.config import WikiConfig
from myrm_agent_harness.toolkits.wiki.core.structure import WikiStructure
from myrm_agent_harness.toolkits.wiki.retrieval import fts_search
from myrm_agent_harness.toolkits.wiki.retrieval.indexer import WikiIndexer


def _page(status: str | None, body: str) -> str:
    status_line = f"publish_status: {status}\n" if status else ""
    return f"---\ntype: concept\n{status_line}---\n\n## Compiled Truth\n{body}\n"


def _new_indexer(root: Path, *, public_dirs: list[Path | str] | None = None) -> WikiIndexer:
    structure = WikiStructure(root, public_dirs=public_dirs or [])
    structure.ensure_structure()
    return WikiIndexer(structure, WikiConfig(enable_hybrid_search=False))


def _hybrid_indexer(root: Path, store: AsyncMock) -> WikiIndexer:
    """An indexer whose page search also asks ``store`` for the pages nearest the question."""
    structure = WikiStructure(root)
    structure.ensure_structure()
    store.collection_exists.return_value = False
    embedding = AsyncMock()
    embedding.embed.return_value = [0.1, 0.2, 0.3]
    embedding.embed_batch.side_effect = lambda chunks: [[0.1, 0.2, 0.3] for _ in chunks]
    return WikiIndexer(structure, WikiConfig(enable_hybrid_search=True), vector_store=store, embedding=embedding)


def _vector_hit(name: str, score: float) -> SearchResult:
    return SearchResult(
        document=VectorDocument(id=name, content="", vector=[], metadata={"concept_name": name}),
        score=score,
    )


async def test_a_draft_page_gives_no_truth_for_context_injection(tmp_path: Path) -> None:
    indexer = _new_indexer(tmp_path / "vault")
    await indexer.upsert("shipped", _page(None, "kelvin shipped notes"))
    await indexer.upsert("work-in-progress", _page("draft", "kelvin unfinished notes"))

    assert "kelvin shipped notes" in (indexer.get_truth("shipped") or "")
    assert indexer.get_truth("work-in-progress") is None
    assert indexer.get_truth("never-indexed") is None


def _drop_publish_table(index_db: Path) -> None:
    """Make the index look like one written before pages had a publish status."""
    conn = sqlite3.connect(index_db)
    try:
        with conn:
            conn.execute("DROP TABLE wiki_index_meta")
    finally:
        conn.close()


async def test_a_page_of_a_shared_index_without_a_publish_table_reads_as_published(tmp_path: Path) -> None:
    shared = _new_indexer(tmp_path / "shared")
    await shared.upsert("handbook", _page(None, "kelvin shared handbook"))
    _drop_publish_table(shared.db_path)
    local = _new_indexer(tmp_path / "local", public_dirs=[tmp_path / "shared"])

    assert "kelvin shared handbook" in (local.get_truth("handbook") or "")


async def test_a_question_of_stop_words_never_reaches_the_index(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    indexer = _new_indexer(tmp_path / "vault")
    await indexer.upsert("alpha", _page(None, "kelvin notes"))

    def index_was_queried(conn: sqlite3.Connection, fts_table: str, columns: str) -> str:
        raise AssertionError("a question without searchable terms must not query the index")

    monkeypatch.setattr(fts_search, "_published_match_select", index_was_queried)

    assert await indexer.search("what is the") == []


async def test_a_vector_hit_on_a_directory_sidecar_is_not_a_page(tmp_path: Path) -> None:
    store = AsyncMock()
    indexer = _hybrid_indexer(tmp_path / "vault", store)
    await indexer.upsert("alpha", _page(None, "kelvin notes"))
    store.search.return_value = [_vector_hit("__sidecar__:L0:docs", 0.9), _vector_hit("alpha", 0.8)]

    results = await indexer.search("kelvin")

    assert [name for name, _ in results] == ["alpha"]
