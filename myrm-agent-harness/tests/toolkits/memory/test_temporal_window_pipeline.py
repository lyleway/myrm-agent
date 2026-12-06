"""Pipeline integration tests: temporal window derivation.

End-to-end through ``MemoryManager.search`` with mocked backends: the
derived temporal window lands on the route trace metadata, explicit bounds
win over derivation (explicit-scope invariance), and the config switch
turns derivation off.
"""

from datetime import UTC, datetime

import pytest

from myrm_agent_harness.toolkits.memory.config import MemoryConfig
from myrm_agent_harness.toolkits.memory.manager import MemoryManager
from myrm_agent_harness.toolkits.memory.protocols.vector import VectorDocument
from myrm_agent_harness.toolkits.memory.protocols.vector import (
    VectorSearchResult as VectorSearchHit,
)
from myrm_agent_harness.toolkits.memory.types import MemoryType


def _doc(doc_id: str, content: str) -> VectorDocument:
    """Vector doc in the BM25-test shape: semantic defaults, fresh timestamps."""
    now = datetime.now(UTC)
    return VectorDocument(
        id=doc_id,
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
        created_at=now,
        updated_at=now,
    )


@pytest.fixture
def memory_config() -> MemoryConfig:
    return MemoryConfig(embedding_model="test-model")


@pytest.fixture
def seeded_vector_store(mock_vector_store):
    """Vector search returns four semantic hits in descending fused order.

    Scroll stays cold (empty) so the BM25 mirror adds no second channel: the
    fused order equals the hit order.
    """
    docs = [
        _doc("doc-a", "部署方案的容量评估"),
        _doc("doc-b", "数据库分片迁移记录"),
        _doc("doc-c", "上周的服务告警复盘"),
        _doc("doc-d", "网关限流参数的调整"),
    ]
    mock_vector_store.scroll.return_value = ([], None)
    mock_vector_store.search.return_value = [
        VectorSearchHit(document=doc, score=score) for doc, score in zip(docs, (0.9, 0.8, 0.7, 0.6), strict=True)
    ]
    return mock_vector_store


def _route_step(trace):
    return next(step for step in trace.steps if step.phase == "route")


async def test_derived_temporal_window_lands_on_route_trace(memory_config, seeded_vector_store, mock_embedding) -> None:
    manager = MemoryManager(
        memory_config,
        user_id="user",
        vector=seeded_vector_store,
        embedding=mock_embedding,
    )
    await manager.search("昨天讨论的部署方案", memory_types=[MemoryType.SEMANTIC])

    trace = manager.last_retrieval_trace
    assert trace is not None
    window = _route_step(trace).metadata["temporal_window"]
    assert window is not None
    assert window["marker"] == "昨天"
    assert window["kind"] == "day"
    assert window["since"] and window["until"]


async def test_explicit_bounds_win_over_derivation(memory_config, seeded_vector_store, mock_embedding) -> None:
    manager = MemoryManager(
        memory_config,
        user_id="user",
        vector=seeded_vector_store,
        embedding=mock_embedding,
    )
    explicit_since = datetime(2026, 9, 1, tzinfo=UTC)
    await manager.search(
        "昨天讨论的部署方案",
        memory_types=[MemoryType.SEMANTIC],
        since=explicit_since,
    )

    trace = manager.last_retrieval_trace
    assert trace is not None
    # An explicit bound is honored untouched: no derived window in the trace.
    assert _route_step(trace).metadata["temporal_window"] is None


async def test_temporal_window_disabled_by_config(memory_config, seeded_vector_store, mock_embedding) -> None:
    from dataclasses import replace

    config = replace(
        memory_config,
        retrieval=replace(memory_config.retrieval, enable_temporal_window=False),
    )
    manager = MemoryManager(
        config,
        user_id="user",
        vector=seeded_vector_store,
        embedding=mock_embedding,
    )
    await manager.search("昨天讨论的部署方案", memory_types=[MemoryType.SEMANTIC])

    trace = manager.last_retrieval_trace
    assert trace is not None
    assert _route_step(trace).metadata["temporal_window"] is None
