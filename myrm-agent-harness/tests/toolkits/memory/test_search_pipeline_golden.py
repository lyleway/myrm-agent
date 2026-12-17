"""Default-state memory search, pinned end to end.

One ``MemoryManager.search`` runs sanitize, route, embed, collect, rank, graph and budget over real SQLite, FTS5,
BM25 and embedded Qdrant backends (a scripted vector store for the failure cases). With no model-backed ranking stage
configured, fixed corpora and queries must keep returning the same entries, order, scores, ``degraded`` flag,
``warning_codes`` and trace stages. The files in ``search_pipeline_default_state/`` (one per scenario) hold that
output: a change that moves any of it fails here instead of shifting recall silently. The retriever's clock is pinned
and every memory carries a fixed age, because the temporal proximity boost moves a score by about a millionth per
second of wall time. Re-pin a scenario's file with ``MYRM_UPDATE_SEARCH_GOLDEN=1`` only for an intended ranking or
trace change, and review the diff line by line.
"""

from __future__ import annotations

import asyncio
import difflib
import hashlib
import json
import math
import os
import re
from datetime import UTC, datetime, timedelta, tzinfo
from pathlib import Path
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest

from myrm_agent_harness.toolkits.memory import retriever as retriever_module
from myrm_agent_harness.toolkits.memory.config import MemoryConfig, RetrievalConfig
from myrm_agent_harness.toolkits.memory.manager import MemoryManager
from myrm_agent_harness.toolkits.memory.protocols.vector import VectorDocument, VectorSearchResult
from myrm_agent_harness.toolkits.memory.relational import SQLiteRelationalStore
from myrm_agent_harness.toolkits.memory.setup import create_local_memory_manager
from myrm_agent_harness.toolkits.memory.types import MemorySearchResult, MemoryType, SemanticMemory
from myrm_agent_harness.toolkits.vector.qdrant.store import QdrantVectorStore

GOLDEN_DIR = Path(__file__).with_name("search_pipeline_default_state")
UPDATE_ENV = "MYRM_UPDATE_SEARCH_GOLDEN"
SCORE_TOLERANCE = 1e-5
NOW = datetime(2026, 1, 1, 12, tzinfo=UTC)

CORPUS = [
    "The deployment pipeline runs unit tests before building the container image.",
    "Alice prefers dark roast coffee and drinks it without sugar.",
    "The quarterly budget review is scheduled for the second Tuesday of March.",
    "Postgres connection pooling is capped at forty connections per worker.",
    "Bob moved from Berlin to Lisbon in the spring of 2023.",
    "The onboarding checklist requires a signed security policy acknowledgement.",
    "Rate limiting on the public API allows sixty requests per minute per key.",
    "Carol is allergic to peanuts and always asks about ingredients.",
    "The release train ships every second Thursday after the freeze on Monday.",
    "Dark mode toggle lives in the appearance tab of the settings page.",
    "The staging database is refreshed from a sanitized production snapshot nightly.",
    "Daniel leads the infrastructure team and reports to the head of engineering.",
    "上周的服务告警复盘记录了网关限流参数的调整过程。",
    "数据库分片迁移在周五晚上完成，回滚预案已经演练过。",
    "用户偏好深色主题，并且希望通知只在工作日发送。",
]
QUERIES = [
    "when does the release ship",
    "who is allergic to nuts",
    "coffee preference",
    "database connection limits",
    "where did Bob move",
    "how many API requests are allowed",
    "settings dark mode",
    "the second Thursday release train and the budget review",
    "what is the policy of the team on the page",
    "every second Tuesday of the month",
    "数据库迁移回滚",
    "深色主题偏好",
    "something nobody ever wrote down",
]
SCRIPTED_QUERY = "数据库的迁移记录"

Observation = dict[str, object]


class _PinnedClock:
    """Stands in for ``datetime`` inside the retriever, which only reads ``now`` from it."""

    @staticmethod
    def now(tz: tzinfo | None = None) -> datetime:
        return NOW if tz is None else NOW.astimezone(tz)


@pytest.fixture(autouse=True)
def pinned_retriever_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(retriever_module, "datetime", _PinnedClock)


class BagOfWordsEmbedder:
    """Hashes each word (each Chinese character) into one of 64 buckets, so cosine similarity follows word overlap."""

    dimension = 64
    _TOKEN = re.compile(r"[a-z0-9]+|[\u4e00-\u9fff]")

    async def embed(self, text: str) -> list[float]:
        vector = [0.0] * self.dimension
        for token in self._TOKEN.findall(text.lower()):
            vector[int.from_bytes(hashlib.sha256(token.encode()).digest()[:4], "big") % self.dimension] += 1.0
        norm = math.sqrt(sum(value * value for value in vector)) or 1.0
        return [value / norm for value in vector]

    async def embed_batch(self, texts: list[str]) -> list[list[float]]:
        return [await self.embed(text) for text in texts]


def _observe(manager: MemoryManager, results: list[MemorySearchResult]) -> Observation:
    """What one search returned and how the pipeline described it (timings left out: they are not deterministic)."""
    trace = manager.last_retrieval_trace
    assert trace is not None
    return {
        "hits": [
            {
                "content": hit.memory.content,
                "type": hit.memory_type.value,
                "score": round(hit.score, 6),
                "raw_score": None if hit.raw_score is None else round(hit.raw_score, 6),
                "ranking_score": None if hit.ranking_score is None else round(hit.ranking_score, 6),
            }
            for hit in results
        ],
        "degraded": trace.degraded,
        "warning_codes": list(trace.warning_codes),
        "steps": [[step.phase, step.status, step.input_count, step.output_count] for step in trace.steps],
    }


async def _store_corpus(manager: MemoryManager, user_id: str) -> None:
    """Fixed ids keep the order of equally scored hits identical from run to run; ages run from 7 to 105 hours."""
    for number, content in enumerate(CORPUS, start=1):
        created = NOW - timedelta(hours=7 * number)
        memory = SemanticMemory(
            id=str(UUID(int=number)), user_id=user_id, content=content, created_at=created, updated_at=created
        )
        await manager.store(memory)


async def _search_all(manager: MemoryManager) -> dict[str, Observation]:
    observed: dict[str, Observation] = {}
    for query in QUERIES:
        results = await manager.search(query, limit=10, track_access=False)
        observed[query] = _observe(manager, results)
    return observed


async def keyword_only(directory: Path) -> dict[str, Observation]:
    """A local manager without an embedding backend: BM25, FTS5 and the claim graph carry the recall."""
    manager = await create_local_memory_manager(directory, None)
    try:
        await _store_corpus(manager, "sandbox_user")
        return await _search_all(manager)
    finally:
        await manager.close()


async def dense(qdrant: QdrantVectorStore, directory: Path, retrieval: RetrievalConfig) -> dict[str, Observation]:
    """Vector search over embedded Qdrant joins BM25 and FTS5 in the fusion."""
    relational = SQLiteRelationalStore(str(directory / "memory.db"))
    config = MemoryConfig(
        embedding_model="test",
        collection_prefix=f"pin{uuid4().hex[:8]}",
        blob_storage_enabled=False,
        retrieval=retrieval,
    )
    manager = MemoryManager(
        config,
        user_id="u1",
        vector=qdrant,
        embedding=BagOfWordsEmbedder(),
        relational=relational,
        namespaces=["global"],
        auto_warmup=False,
    )
    try:
        await _store_corpus(manager, "u1")
        return await _search_all(manager)
    finally:
        await relational.close()


def _scripted_store(vector_store: AsyncMock) -> AsyncMock:
    """Vector search answers four fixed hits in descending score; the cold scroll adds no BM25 channel."""
    created = NOW - timedelta(days=3)
    contents = ["部署方案的容量评估", "数据库分片迁移记录", "上周的服务告警复盘", "网关限流参数的调整"]
    documents = [
        VectorDocument(
            id=f"doc-{name}",
            content=content,
            vector=[0.1] * 768,
            metadata={
                "memory_type": "semantic",
                "importance": 0.5,
                "confidence": 1.0,
                "source_chat_id": "",
                "preference_type": "",
                "preference_strength": 0.0,
                "correction_of": "",
                "access_count": 0,
            },
            created_at=created,
            updated_at=created,
        )
        for name, content in zip("abcd", contents, strict=True)
    ]
    vector_store.scroll.return_value = ([], None)
    vector_store.search.return_value = [
        VectorSearchResult(document=document, score=score)
        for document, score in zip(documents, (0.9, 0.8, 0.7, 0.6), strict=True)
    ]
    return vector_store


async def _scripted_search(manager: MemoryManager) -> dict[str, Observation]:
    results = await manager.search(SCRIPTED_QUERY, memory_types=[MemoryType.SEMANTIC])
    return {SCRIPTED_QUERY: _observe(manager, results)}


async def scripted_dense(vector_store: AsyncMock, embedding: AsyncMock) -> dict[str, Observation]:
    config = MemoryConfig(embedding_model="test-model")
    manager = MemoryManager(config, user_id="user", vector=_scripted_store(vector_store), embedding=embedding)
    return await _scripted_search(manager)


async def vector_search_fails(vector_store: AsyncMock, embedding: AsyncMock) -> dict[str, Observation]:
    """A failing vector backend degrades the search and names the stream; nothing else fails the call."""
    vector_store.scroll.return_value = ([], None)
    vector_store.search.side_effect = RuntimeError("vector backend down")
    config = MemoryConfig(embedding_model="test-model")
    manager = MemoryManager(config, user_id="user", vector=vector_store, embedding=embedding)
    return await _scripted_search(manager)


async def query_embedding_times_out(vector_store: AsyncMock, embedding: AsyncMock) -> dict[str, Observation]:
    """A query embedding past the pipeline budget degrades the search to the channels that need no vector."""

    async def hang(*_args: object, **_kwargs: object) -> list[float]:
        await asyncio.sleep(0.5)
        return [0.1] * 768

    embedding.embed.side_effect = hang
    vector_store.scroll.return_value = ([], None)
    config = MemoryConfig(embedding_model="test-model", retrieval=RetrievalConfig(timeout_seconds=0.05))
    manager = MemoryManager(config, user_id="user", vector=vector_store, embedding=embedding)
    return await _scripted_search(manager)


def _inline(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _render(value: object, depth: int = 0) -> str:
    """One key, hit or trace stage per line, so a moved score or a changed stage shows up as one changed line."""
    pad = " " * (depth + 1)
    if isinstance(value, dict):
        rows = [
            f"{pad}{json.dumps(key, ensure_ascii=False)}: {_render(value[key], depth + 1)}" for key in sorted(value)
        ]
        return "{\n" + ",\n".join(rows) + "\n" + " " * depth + "}"
    if isinstance(value, list) and any(isinstance(item, dict | list) for item in value):
        return "[\n" + ",\n".join(pad + _inline(item) for item in value) + "\n" + " " * depth + "]"
    return _inline(value)


def _same(observed: object, pinned: object) -> bool:
    """Equal in every field; a score may differ by float noise (platform math, rounding to six places), no more."""
    if isinstance(observed, dict) and isinstance(pinned, dict):
        return observed.keys() == pinned.keys() and all(_same(value, pinned[key]) for key, value in observed.items())
    if isinstance(observed, list) and isinstance(pinned, list):
        return len(observed) == len(pinned) and all(map(_same, observed, pinned))
    if isinstance(observed, float) and isinstance(pinned, float):
        return abs(observed - pinned) <= SCORE_TOLERANCE
    return observed == pinned


def _check(scenario: str, observed: dict[str, Observation]) -> None:
    """Compares one scenario with its pinned file; with ``MYRM_UPDATE_SEARCH_GOLDEN=1`` it pins the output instead."""
    golden_file = GOLDEN_DIR / f"{scenario}.json"
    if os.environ.get(UPDATE_ENV) == "1":
        golden_file.write_text(_render(observed) + "\n", encoding="utf-8")
        return
    pinned: dict[str, Observation] = json.loads(golden_file.read_text(encoding="utf-8"))
    if not _same(observed, pinned):
        changes = difflib.unified_diff(
            _render(pinned).splitlines(),
            _render(observed).splitlines(),
            "pinned",
            "observed",
            lineterm="",
            n=1,
        )
        pytest.fail(f"{scenario} moved away from the pinned output:\n" + "\n".join(changes), pytrace=False)


@pytest.mark.slow
async def test_keyword_only_search_matches_the_pinned_output(tmp_path: Path) -> None:
    _check("keyword_only", await keyword_only(tmp_path))


async def test_dense_search_matches_the_pinned_output(qdrant: QdrantVectorStore, tmp_path: Path) -> None:
    _check("dense", await dense(qdrant, tmp_path, RetrievalConfig()))


async def test_dense_ranking_without_the_relevance_cutoff_matches_the_pinned_output(
    qdrant: QdrantVectorStore, tmp_path: Path
) -> None:
    _check("dense_without_cutoff", await dense(qdrant, tmp_path, RetrievalConfig(min_relevance_score=0.0)))


async def test_scripted_vector_hits_match_the_pinned_output(
    mock_vector_store: AsyncMock, mock_embedding: AsyncMock
) -> None:
    _check("scripted_dense", await scripted_dense(mock_vector_store, mock_embedding))


async def test_a_failing_vector_search_matches_the_pinned_degradation(
    mock_vector_store: AsyncMock, mock_embedding: AsyncMock
) -> None:
    _check("vector_search_fails", await vector_search_fails(mock_vector_store, mock_embedding))


async def test_a_slow_query_embedding_matches_the_pinned_degradation(
    mock_vector_store: AsyncMock, mock_embedding: AsyncMock
) -> None:
    _check("query_embedding_times_out", await query_embedding_times_out(mock_vector_store, mock_embedding))
