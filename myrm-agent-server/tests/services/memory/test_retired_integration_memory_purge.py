"""Real-store tests for the purge of what the retired integration-memory sync left behind.

The vector store is a real embedded Qdrant under ``tmp_path`` and the graph files are real SQLite
files, so every case is judged by what remains in the store and on disk, not by the calls made.
"""

from __future__ import annotations

import sqlite3
from collections.abc import AsyncIterator
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from myrm_agent_harness.toolkits.context_bundle import ContextBundleFacade
from myrm_agent_harness.toolkits.vector.base import VectorDocument
from myrm_agent_harness.toolkits.vector.qdrant.factory import create_embedded_store, evict_embedded_store
from myrm_agent_harness.toolkits.vector.qdrant.store import QdrantVectorStore

from app.services.memory.imports import retired_integration_memory_purge as purge_module
from app.services.memory.imports.retired_integration_memory_purge import (
    RETIRED_GRAPH_DB,
    RETIRED_VECTOR_COLLECTION,
    purge_retired_integration_memory,
)

SURVIVING_COLLECTION = "semantic_memory"
SURVIVING_GRAPH_DB = "memory_graph.db"
_DIMENSION = 4


@pytest.fixture
async def store(tmp_path: Path) -> AsyncIterator[QdrantVectorStore]:
    qdrant_path = str(tmp_path / "qdrant")
    embedded = await create_embedded_store(path=qdrant_path, default_dimension=_DIMENSION)
    with (
        patch.object(purge_module, "create_default_vector_store", new=AsyncMock(return_value=embedded)),
        patch.object(purge_module, "settings", SimpleNamespace(database=SimpleNamespace(state_dir=str(tmp_path)))),
    ):
        yield embedded
    await evict_embedded_store(qdrant_path)


@pytest.fixture
def memory_path(tmp_path: Path) -> Path:
    return ContextBundleFacade.from_state_dir(tmp_path, ensure_layout=False).memory_path()


async def _seed_collection(store: QdrantVectorStore, name: str) -> None:
    await store.create_collection(name, dimension=_DIMENSION)
    await store.upsert(name, [VectorDocument(content=f"row of {name}", vector=[0.1, 0.2, 0.3, 0.4])])


def _create_sqlite(path: Path) -> None:
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute("CREATE TABLE nodes (id TEXT PRIMARY KEY)")
        connection.execute("INSERT INTO nodes VALUES ('node-1')")


def _node_ids(path: Path) -> list[tuple[str]]:
    with closing(sqlite3.connect(path)) as connection:
        return connection.execute("SELECT id FROM nodes").fetchall()


async def test_purge_removes_the_retired_stores_and_keeps_every_other_one(store: QdrantVectorStore, memory_path: Path) -> None:
    await _seed_collection(store, RETIRED_VECTOR_COLLECTION)
    await _seed_collection(store, SURVIVING_COLLECTION)
    memory_path.mkdir(parents=True)
    _create_sqlite(memory_path / RETIRED_GRAPH_DB)
    (memory_path / f"{RETIRED_GRAPH_DB}-wal").touch()
    (memory_path / f"{RETIRED_GRAPH_DB}-shm").touch()
    _create_sqlite(memory_path / SURVIVING_GRAPH_DB)

    removed = await purge_retired_integration_memory()

    assert removed == [
        f"vector collection {RETIRED_VECTOR_COLLECTION}",
        RETIRED_GRAPH_DB,
        f"{RETIRED_GRAPH_DB}-shm",
        f"{RETIRED_GRAPH_DB}-wal",
    ]
    assert not await store.collection_exists(RETIRED_VECTOR_COLLECTION)
    assert sorted(path.name for path in memory_path.iterdir()) == [SURVIVING_GRAPH_DB]
    assert await store.count(SURVIVING_COLLECTION) == 1
    assert _node_ids(memory_path / SURVIVING_GRAPH_DB) == [("node-1",)]


async def test_a_second_purge_finds_nothing_and_leaves_the_survivors(store: QdrantVectorStore, memory_path: Path) -> None:
    await _seed_collection(store, RETIRED_VECTOR_COLLECTION)
    await _seed_collection(store, SURVIVING_COLLECTION)
    memory_path.mkdir(parents=True)
    _create_sqlite(memory_path / RETIRED_GRAPH_DB)
    assert await purge_retired_integration_memory()

    assert await purge_retired_integration_memory() == []
    assert await store.collection_exists(SURVIVING_COLLECTION)


async def test_a_deployment_that_never_ran_the_sync_is_left_untouched(store: QdrantVectorStore, memory_path: Path) -> None:
    await _seed_collection(store, SURVIVING_COLLECTION)

    assert await purge_retired_integration_memory() == []

    assert await store.count(SURVIVING_COLLECTION) == 1
    assert not memory_path.exists()
