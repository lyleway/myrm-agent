"""Pipeline test: caller-supplied signal weights reach the ranking of a real search.

``MemoryManager.search(dynamic_signal_weights=...)`` is how a learned preference (for example
"this user wants recent material") is applied to one query. The arithmetic of a weight override
and the manager's pass-through each have their own tests; this file pins the link between them,
the search orchestrator, and that an override stays scoped to the search that asked for it.
"""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest

from myrm_agent_harness.toolkits.memory.config import MemoryConfig
from myrm_agent_harness.toolkits.memory.manager import MemoryManager
from myrm_agent_harness.toolkits.memory.protocols.vector import VectorDocument
from myrm_agent_harness.toolkits.memory.protocols.vector import (
    VectorSearchResult as VectorSearchHit,
)
from myrm_agent_harness.toolkits.memory.types import MemoryType

# Both overrides below move the year-old memory by roughly 0.3-0.4; recency drift between two
# identical searches moves it by well under 0.001.
MATERIAL_LIFT = 0.1


def _doc(doc_id: str, content: str, *, age_days: int) -> VectorDocument:
    created = datetime.now(UTC) - timedelta(days=age_days)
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
        created_at=created,
        updated_at=created,
    )


@pytest.fixture
def manager(mock_vector_store: AsyncMock, mock_embedding: AsyncMock) -> MemoryManager:
    """The better match is over a year old; the weaker match was written today."""
    mock_vector_store.scroll.return_value = ([], None)
    mock_vector_store.search.return_value = [
        VectorSearchHit(document=_doc("stale", "老的部署方案记录", age_days=400), score=0.9),
        VectorSearchHit(document=_doc("fresh", "最近的部署方案记录", age_days=0), score=0.8),
    ]
    return MemoryManager(
        MemoryConfig(embedding_model="test-model"),
        user_id="user",
        vector=mock_vector_store,
        embedding=mock_embedding,
    )


async def _scores(manager: MemoryManager, weights: dict[str, float] | None = None) -> dict[str, float]:
    results = await manager.search(
        "部署方案",
        memory_types=[MemoryType.SEMANTIC],
        track_access=False,
        dynamic_signal_weights=weights,
    )
    return {result.memory.id: result.score for result in results}


@pytest.mark.parametrize(
    "weights",
    [{"recency": 0.01}, {"semantic": 50.0}],
    ids=["recency-discounted", "relevance-emphasised"],
)
async def test_a_preference_override_lifts_a_relevant_old_memory(
    manager: MemoryManager, weights: dict[str, float]
) -> None:
    baseline = await _scores(manager)
    shifted = await _scores(manager, weights)

    # A margin, not a bare ``>``: two identical searches differ by clock drift alone.
    assert shifted["stale"] > baseline["stale"] + MATERIAL_LIFT, (
        "the override must reach the stage that scores candidates"
    )


async def test_an_override_applies_to_its_own_search_only(manager: MemoryManager) -> None:
    before = await _scores(manager)
    await _scores(manager, {"recency": 0.01})
    after = await _scores(manager)

    assert after == pytest.approx(before, abs=1e-3), "a later search must not inherit an earlier preference"
