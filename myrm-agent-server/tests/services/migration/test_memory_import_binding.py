"""Competitor memory imports are written through a manager bound to the global namespace.

[INPUT]
app.services.migration.memory_import_binding (POS: factory of the manager that import confirm and rollback use)
app.services.agent.platform_config::load_platform_embedding_config (POS: stored embedding setting, ``None`` while unset)

[OUTPUT]
That the import manager writes to the global namespace, needs no approval, and follows the stored embedding setting.

[POS]
Unit tests with the manager factory replaced.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from myrm_agent_harness.toolkits.retriever.embedding.factory import EmbeddingConfig

from app.services.migration.memory_import_binding import create_global_import_memory_manager

_MODULE = "app.services.migration.memory_import_binding"


@pytest.mark.parametrize(
    "embedding",
    [EmbeddingConfig(model="text-embedding-3-small", api_key="sk-embedding"), None],
    ids=["dense", "keyword-mode"],
)
async def test_the_import_manager_is_global_scoped_and_follows_the_stored_embedding(
    embedding: EmbeddingConfig | None,
) -> None:
    manager = object()

    with (
        patch(f"{_MODULE}.load_platform_embedding_config", AsyncMock(return_value=embedding)),
        patch(f"{_MODULE}.create_memory_manager", AsyncMock(return_value=manager)) as create,
    ):
        assert await create_global_import_memory_manager() is manager

    binding, passed_embedding = create.await_args_list[-1].args
    assert binding.namespaces[0] == "global", "imported facts are written to the global scope first"
    assert passed_embedding is embedding
    assert create.await_args_list[-1].kwargs == {"approval_required": False}
