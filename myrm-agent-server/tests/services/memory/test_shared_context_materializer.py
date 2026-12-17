"""Shared-context proposal materializer: which proposals may be approved, what is written, and how the manager is bound.

[INPUT]
app.services.memory.shared_context.shared_context_materializer (POS: approves a write proposal and persists it into the governed shared namespace)
app.services.memory.shared_context.shared_context::SharedContextService (POS: proposal and context store, replaced by an in-memory fake here)

[OUTPUT]
That an unknown, already approved, non-pending or inactive-context proposal is answered without a write, that an episodic
proposal is written with bounded importance and a defaulted event type, that an unsupported memory type writes nothing, and that the
manager is bound to the context's own namespace and follows the stored embedding setting.

[POS]
Unit tests; the semantic write and the idempotent retry against a real database are in ``test_shared_context_service.py``.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from myrm_agent_harness.toolkits.memory.types import EpisodicMemory
from myrm_agent_harness.toolkits.retriever.embedding.factory import EmbeddingConfig
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.memory.shared_context.shared_context_materializer import (
    SharedContextProposalMaterializer,
    _bounded_importance,
    _optional_string,
    _scalar_metadata,
    _string_list,
)

_MODULE = "app.services.memory.shared_context.shared_context_materializer"


def _proposal(**overrides: object) -> SimpleNamespace:
    fields: dict[str, object] = {
        "id": "p1",
        "status": "pending",
        "context_id": "c1",
        "memory_type": "semantic",
        "content": "Customer A prefers concise weekly reports.",
        "metadata_json": None,
        "source_type": "manual",
        "source_id": None,
    }
    fields.update(overrides)
    return SimpleNamespace(**fields)


class _FakeService:
    """The slice of ``SharedContextService`` the materializer calls, over one proposal and one context."""

    def __init__(
        self, proposal: SimpleNamespace | None, context: SimpleNamespace | None, *, updated: SimpleNamespace | None = None
    ) -> None:
        self.proposal = proposal
        self.context = context
        self.updated = updated
        self.statuses: list[tuple[str, str]] = []

    async def get_write_proposal(self, proposal_id: str) -> SimpleNamespace | None:
        return self.proposal

    async def get_context(self, context_id: str) -> SimpleNamespace | None:
        return self.context

    async def set_write_proposal_status(self, proposal_id: str, status: str) -> SimpleNamespace | None:
        self.statuses.append((proposal_id, status))
        return self.updated


def _active_context() -> SimpleNamespace:
    return SimpleNamespace(status="active", namespace="shared:c1")


def _manager() -> SimpleNamespace:
    return SimpleNamespace(search=AsyncMock(return_value=[]), store=AsyncMock())


def _materializer() -> SharedContextProposalMaterializer:
    return SharedContextProposalMaterializer(cast(AsyncSession, MagicMock()))


async def _approve(service: _FakeService, manager: SimpleNamespace | None = None) -> object:
    """Approve the fake service's proposal with ``manager`` standing in for the one built for the namespace."""
    with (
        patch(f"{_MODULE}.SharedContextService", lambda session: service),
        patch.object(SharedContextProposalMaterializer, "_create_memory_manager", AsyncMock(return_value=manager or _manager())),
    ):
        return await _materializer().approve_write_proposal("p1")


async def test_an_unknown_proposal_is_answered_with_nothing() -> None:
    assert await _approve(_FakeService(None, None)) is None


async def test_an_already_approved_proposal_is_returned_without_building_a_manager() -> None:
    approved = _proposal(status="approved")
    service = _FakeService(approved, _active_context())

    with (
        patch(f"{_MODULE}.SharedContextService", lambda session: service),
        patch.object(SharedContextProposalMaterializer, "_create_memory_manager", AsyncMock()) as build,
    ):
        returned = await _materializer().approve_write_proposal("p1")

    assert returned is not None
    assert (returned.id, returned.status) == ("p1", "approved")
    build.assert_not_awaited()
    assert service.statuses == []


@pytest.mark.parametrize("status", ["rejected", "dismissed"])
async def test_a_proposal_that_is_no_longer_pending_cannot_be_approved(status: str) -> None:
    with pytest.raises(ValueError, match="not pending"):
        await _approve(_FakeService(_proposal(status=status), _active_context()))


@pytest.mark.parametrize(
    "context", [None, SimpleNamespace(status="archived", namespace="shared:c1")], ids=["missing", "archived"]
)
async def test_a_proposal_of_an_inactive_context_cannot_be_approved(context: SimpleNamespace | None) -> None:
    with pytest.raises(ValueError, match="not active"):
        await _approve(_FakeService(_proposal(), context))


async def test_an_episodic_proposal_is_written_with_bounded_importance_and_a_defaulted_event_type() -> None:
    proposal = _proposal(
        memory_type="episodic",
        source_type="chat_history",
        source_id="msg-9",
        metadata_json={"importance": 7, "event_type": "  ", "related_entities": ["Acme", " ", 3], "source_chat_id": "chat-1"},
    )
    service = _FakeService(proposal, _active_context())
    manager = _manager()

    approved = await _approve(service, manager)

    assert approved is proposal, "a status update that returns nothing falls back to the proposal read earlier"
    assert service.statuses == [("p1", "approved")]
    (memory,) = manager.store.await_args.args
    assert manager.store.await_args.kwargs == {"_bypass_approval": True}
    assert isinstance(memory, EpisodicMemory)
    assert memory.importance == 1.0
    assert memory.event_type == "shared_context"
    assert memory.related_entities == ["Acme", "3"]
    assert memory.source_chat_id == "chat-1"
    assert memory.source_message_id == "msg-9", "a chat-history proposal points at the message it came from"
    assert memory.metadata["shared_context_source_id"] == "msg-9"


async def test_the_updated_proposal_is_what_an_approval_returns() -> None:
    updated = _proposal(status="approved")

    assert await _approve(_FakeService(_proposal(), _active_context(), updated=updated)) is updated


async def test_an_unsupported_memory_type_writes_nothing() -> None:
    manager = _manager()

    with pytest.raises(ValueError, match="Unsupported shared context memory type"):
        await _approve(_FakeService(_proposal(memory_type="procedural"), _active_context()), manager)

    manager.store.assert_not_awaited()


@pytest.mark.parametrize(
    "embedding",
    [EmbeddingConfig(model="text-embedding-3-small", api_key="sk-embedding"), None],
    ids=["dense", "keyword-mode"],
)
async def test_the_manager_is_bound_to_the_context_namespace_and_follows_the_stored_embedding(
    embedding: EmbeddingConfig | None,
) -> None:
    manager = object()

    with (
        patch(f"{_MODULE}.load_platform_embedding_config", AsyncMock(return_value=embedding)),
        patch(f"{_MODULE}.create_memory_manager", AsyncMock(return_value=manager)) as create,
    ):
        built = await _materializer()._create_memory_manager("shared:c1")

    assert built is manager
    binding, passed_embedding = create.await_args_list[-1].args
    assert "shared:c1" in binding.namespaces
    assert binding.agent_id == "shared-context"
    assert passed_embedding is embedding
    assert create.await_args_list[-1].kwargs == {"approval_required": False}


def test_only_scalar_metadata_survives_into_the_memory() -> None:
    raw: dict[str, object] = {"a": "x", "b": 2, "c": 1.5, "d": True, "e": {"nested": 1}, "f": None}

    assert _scalar_metadata(raw) == {"a": "x", "b": 2, "c": 1.5, "d": True}


def test_list_and_string_normalisation_drops_blanks_and_non_lists() -> None:
    assert _string_list("not a list") == []
    assert _string_list(["a", " ", "", 4]) == ["a", "4"]
    assert _optional_string(None) is None
    assert _optional_string("  ") is None
    assert _optional_string(" x ") == "x"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [(0.4, 0.4), (7, 1.0), (-3, 0.0), (True, 0.5), ("high", 0.5), (None, 0.5)],
)
def test_importance_is_bounded_and_defaults_for_anything_that_is_not_a_number(raw: object, expected: float) -> None:
    assert _bounded_importance(raw) == expected
