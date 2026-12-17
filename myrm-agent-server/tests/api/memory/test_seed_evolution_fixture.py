"""Local-only evolution-history Chrome E2E seed: the retrieval bootstrap, the seeded merge/correction chain, its failures.

[INPUT]
app.api.memory.test_seed (POS: local-only memory fixtures for the Chrome E2E; the pending-proposal route is in test_pending_proposal_seed.py)
app.services.config.service::config_service (POS: stored retrieval settings, replaced by a recorder here)

[OUTPUT]
That the retrieval bootstrap writes the placeholder embedding only when none is stored and keeps the other stored keys, that
the seed route is 404 outside local mode, stores a memory, its merge audit copy and a correction pointing at it with vectors
sized to the live collection, and answers 500 with the reason for a non-semantic result, a lost correction chain or a store failure.

[POS]
Unit tests: a fake memory manager records the writes, so no vector store or embedding service is touched.
"""

from __future__ import annotations

from collections.abc import Iterator
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx2
import pytest
from fastapi.testclient import TestClient
from myrm_agent_harness.toolkits.memory.types import EpisodicMemory, SemanticMemory
from myrm_agent_harness.toolkits.retriever.embedding.factory import EmbeddingConfig

from app.api.memory import test_seed
from tests.support.minimal_app import build_minimal_app

_SEED_URL = "/api/v1/memory/test/seed-evolution-fixture"
_CONFIG_SERVICE = "app.services.config.service.config_service"
_INVALIDATE = "app.core.channel_bridge.config_cache.invalidate_user_configs_cache"

app = build_minimal_app(preset="memory")


class _CollectionInspector:
    """A vector backend that reports the live dimension of a collection, the way Qdrant does."""

    def __init__(self, dimension: int | None) -> None:
        self._dimension = dimension
        self.asked: list[str] = []

    async def get_collection_info(self, name: str) -> SimpleNamespace:
        self.asked.append(name)
        return SimpleNamespace(dimension=self._dimension)


class _FakeManager:
    """Records every write; ``results`` lets a test replace what the n-th ``store`` call answers."""

    def __init__(self, vector: object | None = None, results: dict[int, object] | None = None) -> None:
        self._vector = vector
        self._config = SimpleNamespace(semantic_collection="semantic_memories")
        self.stored: list[SemanticMemory] = []
        self._results = results or {}

    async def store(self, memory: SemanticMemory, *, _bypass_approval: bool = False) -> object:
        assert _bypass_approval, "the fixture writes around the approval queue"
        self.stored.append(memory)
        return self._results.get(len(self.stored), memory)


class _OfflineManager(_FakeManager):
    async def store(self, memory: SemanticMemory, *, _bypass_approval: bool = False) -> object:
        raise RuntimeError("vector store offline")


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)


@pytest.fixture
def seeding() -> Iterator[AsyncMock]:
    """A local-mode run with the retrieval bootstrap replaced; yields that bootstrap."""
    with (
        patch("app.api.memory.test_seed.is_local_mode", return_value=True),
        patch("app.api.memory.test_seed._ensure_embedding_configured", new=AsyncMock()) as bootstrap,
    ):
        yield bootstrap


def _seed(client: TestClient, manager: _FakeManager) -> httpx2.Response:
    with patch("app.api.memory.test_seed._create_seed_manager", new=AsyncMock(return_value=manager)):
        return client.post(_SEED_URL)


def test_the_seed_is_not_found_outside_local_mode(client: TestClient) -> None:
    with patch("app.api.memory.test_seed.is_local_mode", return_value=False):
        assert client.post(_SEED_URL).status_code == 404


def test_the_seed_stores_a_memory_its_merge_audit_and_a_correction_that_points_at_it(
    client: TestClient, seeding: AsyncMock
) -> None:
    manager = _FakeManager()

    response = _seed(client, manager)

    assert response.status_code == 200
    base, audited, correction = manager.stored
    assert response.json() == {"id": str(audited.id), "correction_id": str(correction.id), "status": "seeded"}
    assert audited.id == base.id
    assert (audited.merge_count, "REPLACE" in audited.merge_history) == (2, True)
    assert correction.correction_of == str(base.id)
    assert [len(memory.embedding or []) for memory in manager.stored] == [1024, 1024, 1024]
    seeding.assert_awaited_once()


@pytest.mark.parametrize(("reported", "expected"), [(8, 8), (None, 1024)])
def test_the_vectors_are_sized_to_the_live_collection_when_it_reports_a_dimension(
    client: TestClient, seeding: AsyncMock, reported: int | None, expected: int
) -> None:
    inspector = _CollectionInspector(reported)
    manager = _FakeManager(vector=inspector)

    assert _seed(client, manager).status_code == 200

    assert inspector.asked == ["semantic_memories"]
    assert {len(memory.embedding or []) for memory in manager.stored} == {expected}


def test_a_store_that_answers_a_non_semantic_memory_is_a_500(client: TestClient, seeding: AsyncMock) -> None:
    manager = _FakeManager(results={1: EpisodicMemory(content="an event", event_type="note")})

    response = _seed(client, manager)

    assert response.status_code == 500
    assert response.json()["detail"] == "seed store returned non-semantic memory"


def test_a_correction_that_lost_its_link_is_a_500(client: TestClient, seeding: AsyncMock) -> None:
    unlinked = SemanticMemory(content="user prefers dark mode (corrected v1)")
    manager = _FakeManager(results={3: unlinked})

    response = _seed(client, manager)

    assert response.status_code == 500
    assert response.json()["detail"] == "correction chain not persisted"


def test_a_store_failure_is_reported_with_its_reason(client: TestClient, seeding: AsyncMock) -> None:
    response = _seed(client, _OfflineManager())

    assert response.status_code == 500
    assert response.json()["detail"] == "vector store offline"


def _retrieval_record(value: object) -> MagicMock:
    record = MagicMock()
    record.value = value
    return record


async def test_the_bootstrap_writes_the_placeholder_embedding_and_keeps_the_other_stored_keys() -> None:
    service = MagicMock()
    service.get = AsyncMock(return_value=_retrieval_record({"embeddingConfig": {}, "searchTopK": 7}))
    service.set = AsyncMock()

    with patch(_CONFIG_SERVICE, service), patch(_INVALIDATE) as invalidate:
        await test_seed._ensure_embedding_configured()

    service.get.assert_awaited_once_with("retrieval")
    (key, merged), kwargs = service.set.await_args.args, service.set.await_args.kwargs
    assert key == "retrieval"
    assert kwargs == {"device_id": "e2e-fixture"}
    assert merged["searchTopK"] == 7
    assert merged["embeddingApplied"] is True
    assert isinstance(merged["embeddingAppliedAt"], int)
    assert merged["embeddingConfig"] == test_seed._E2E_EMBEDDING_CONFIG
    invalidate.assert_called_once_with()


@pytest.mark.parametrize("stored", [None, _retrieval_record("not a mapping")], ids=["no-row", "foreign-value"])
async def test_the_bootstrap_starts_from_an_empty_setting_when_nothing_usable_is_stored(stored: MagicMock | None) -> None:
    service = MagicMock()
    service.get = AsyncMock(return_value=stored)
    service.set = AsyncMock()

    with patch(_CONFIG_SERVICE, service), patch(_INVALIDATE):
        await test_seed._ensure_embedding_configured()

    (_, merged) = service.set.await_args.args
    assert set(merged) == {"embeddingApplied", "embeddingAppliedAt", "embeddingConfig"}


async def test_the_bootstrap_leaves_a_stored_embedding_alone() -> None:
    service = MagicMock()
    service.get = AsyncMock(return_value=_retrieval_record({"embeddingConfig": {"model": "text-embedding-3-small"}}))
    service.set = AsyncMock()

    with patch(_CONFIG_SERVICE, service), patch(_INVALIDATE) as invalidate:
        await test_seed._ensure_embedding_configured()

    service.set.assert_not_awaited()
    invalidate.assert_not_called()


@pytest.mark.parametrize("embedding", [EmbeddingConfig(model="text-embedding-3-small", api_key="sk-embedding"), None])
async def test_the_seed_manager_follows_the_stored_embedding_and_skips_approval(embedding: EmbeddingConfig | None) -> None:
    manager = object()

    with (
        patch("app.services.agent.platform_config.load_platform_embedding_config", AsyncMock(return_value=embedding)),
        patch("app.core.memory.adapters.setup.create_memory_manager", AsyncMock(return_value=manager)) as create,
    ):
        assert await test_seed._create_seed_manager() is manager

    assert create.await_args_list[-1].args[1] is embedding
    assert create.await_args_list[-1].kwargs == {"approval_required": False}
