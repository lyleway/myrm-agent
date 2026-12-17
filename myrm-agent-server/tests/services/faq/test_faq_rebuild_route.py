"""FAQ index rebuild route: it needs the stored embedding and rebuilds with exactly that service and the default vector store.

[INPUT]
app.api.faq.router::rebuild_index (POS: ``POST /faq/{agent_id}/rebuild-index``)
app.services.agent.platform_config::load_platform_embedding_config (POS: stored embedding setting, ``None`` while unset)

[OUTPUT]
That a rebuild without a stored embedding is a 409 that names where to set it and touches neither the embedding service
nor the vector store, and that with one the corpus service receives the service built from that setting and the default
vector store, and the route reports how many entries were indexed.

[POS]
Unit tests with the corpus service, embedding client and vector store replaced; the rebuild itself is in ``test_faq_rebuild_index.py``.
"""

from __future__ import annotations

from importlib import import_module
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException
from myrm_agent_harness.toolkits.retriever.embedding.factory import EmbeddingConfig

# ``app.api.faq`` re-exports its APIRouter as ``router``, so the module is fetched by name.
faq_router = import_module("app.api.faq.router")
_LOAD_EMBEDDING = "app.services.agent.platform_config.load_platform_embedding_config"
_GET_SERVICE = "myrm_agent_harness.toolkits.retriever.embedding.factory.get_embedding_service"
_DEFAULT_STORE = "app.core.retriever.vector.defaults.create_default_vector_store"


async def test_a_rebuild_without_a_stored_embedding_is_refused_before_anything_is_touched(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    corpus = MagicMock()
    corpus.rebuild_index = AsyncMock()
    monkeypatch.setattr(faq_router, "_corpus_service", corpus)

    with (
        patch(_LOAD_EMBEDDING, AsyncMock(return_value=None)),
        patch(_GET_SERVICE) as get_service,
        patch(_DEFAULT_STORE, AsyncMock()) as default_store,
        pytest.raises(HTTPException) as refusal,
    ):
        await faq_router.rebuild_index("agent-1")

    assert refusal.value.status_code == 409
    assert "Settings > Retrieval" in refusal.value.detail
    get_service.assert_not_called()
    default_store.assert_not_awaited()
    corpus.rebuild_index.assert_not_awaited()


async def test_a_rebuild_indexes_with_the_stored_embedding_and_the_default_vector_store(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stored = EmbeddingConfig(model="text-embedding-3-small", api_key="sk-embedding")
    service, store = object(), object()
    corpus = MagicMock()
    corpus.rebuild_index = AsyncMock(return_value=3)
    monkeypatch.setattr(faq_router, "_corpus_service", corpus)

    with (
        patch(_LOAD_EMBEDDING, AsyncMock(return_value=stored)),
        patch(_GET_SERVICE, return_value=service) as get_service,
        patch(_DEFAULT_STORE, AsyncMock(return_value=store)),
    ):
        response = await faq_router.rebuild_index("agent-1")

    assert response.indexed == 3
    get_service.assert_called_once_with(stored)
    corpus.rebuild_index.assert_awaited_once_with("agent-1", service, store)
