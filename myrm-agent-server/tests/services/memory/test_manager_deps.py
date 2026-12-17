"""Memory HTTP dependencies: the manager follows the stored embedding setting and a failure never reaches the caller raw.

[INPUT]
app.services.memory.manager_deps (POS: FastAPI dependencies that build the request's MemoryManager)
app.services.agent.platform_config::load_platform_embedding_config (POS: stored embedding setting, ``None`` while unset)

[OUTPUT]
That all three dependencies hand the stored embedding setting (or its absence, i.e. keyword mode) to the manager factory,
that review/backup callers get an approval-gated manager and CRUD callers an ungated one, that a factory failure is a 503
for the required dependencies and ``None`` for the optional one.

[POS]
Unit tests with the manager factory replaced; the default-install path through the real rows is
``test_memory_fresh_install.py``.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException
from myrm_agent_harness.toolkits.retriever.embedding.factory import EmbeddingConfig

from app.services.memory.manager_deps import (
    get_crud_memory_manager,
    get_memory_manager,
    get_optional_memory_manager,
)

_LOAD_EMBEDDING = "app.services.agent.platform_config.load_platform_embedding_config"
_CREATE_MANAGER = "app.core.memory.adapters.setup.create_memory_manager"
_STORED = EmbeddingConfig(model="text-embedding-3-small", api_key="sk-embedding")

_Dependency = Callable[..., Awaitable[object]]


@pytest.mark.parametrize(
    ("dependency", "approval_required"),
    [(get_memory_manager, True), (get_crud_memory_manager, False), (get_optional_memory_manager, False)],
)
@pytest.mark.parametrize("embedding", [_STORED, None], ids=["dense", "keyword-mode"])
async def test_the_manager_is_built_from_the_stored_embedding_setting(
    dependency: _Dependency, approval_required: bool, embedding: EmbeddingConfig | None
) -> None:
    manager = object()

    with (
        patch(_LOAD_EMBEDDING, AsyncMock(return_value=embedding)),
        patch(_CREATE_MANAGER, AsyncMock(return_value=manager)) as create,
    ):
        assert await dependency(user_id="local-user") is manager

    binding, passed_embedding = create.await_args_list[-1].args
    assert passed_embedding is embedding
    assert create.await_args_list[-1].kwargs == {"approval_required": approval_required}
    assert binding.namespaces, "the manager is bound to the user's own memory scope"


@pytest.mark.parametrize("dependency", [get_memory_manager, get_crud_memory_manager])
async def test_a_required_dependency_answers_503_when_the_manager_cannot_be_built(dependency: _Dependency) -> None:
    with (
        patch(_LOAD_EMBEDDING, AsyncMock(return_value=None)),
        patch(_CREATE_MANAGER, AsyncMock(side_effect=RuntimeError("vector store offline"))),
        pytest.raises(HTTPException) as refusal,
    ):
        await dependency(user_id="local-user")

    assert refusal.value.status_code == 503
    assert refusal.value.detail == "Memory system unavailable"


async def test_the_optional_dependency_yields_none_when_the_manager_cannot_be_built() -> None:
    with (
        patch(_LOAD_EMBEDDING, AsyncMock(side_effect=RuntimeError("settings unreadable"))),
        patch(_CREATE_MANAGER, AsyncMock()) as create,
    ):
        assert await get_optional_memory_manager(user_id="local-user") is None

    create.assert_not_awaited()
