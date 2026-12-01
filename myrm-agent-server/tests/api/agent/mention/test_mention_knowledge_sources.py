"""Wiki concepts and prior chats behind the @-mention references.

[INPUT]
- app.services.agent.params.mention (POS: wiki and prior-chat handlers)

[OUTPUT]
- Branch coverage for the missing, excluded, incognito, oversize and rebuilt-index paths of both kinds

[POS]
Both kinds read a store the user may have emptied or excluded; these tests pin the explicit fragment each state gets
instead of a silent drop.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.services.agent.params import mention
from app.services.agent.params.mention.references import prior_chat as mention_prior_chat


class _NoSessionUow:
    """UnitOfWork stand-in whose session is unavailable, so the recall rebuild is skipped."""

    session = None

    async def __aenter__(self) -> "_NoSessionUow":
        return self

    async def __aexit__(self, *args: object) -> bool:
        return False


@pytest.mark.asyncio
async def test_wiki_concept_part_reports_a_missing_concept(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "myrm_agent_harness.toolkits.wiki.WikiStructure",
        lambda vault_path: SimpleNamespace(resolve_concept_file_path=lambda name: None),
    )

    part, consumed = await mention._wiki_concept_part("ghost", 0)

    assert "concept not found" in part
    assert consumed == 0


@pytest.mark.asyncio
async def test_wiki_concept_part_reads_the_concept_file(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    concept = tmp_path / "concept.md"
    concept.write_text("body", encoding="utf-8")
    monkeypatch.setattr(
        "myrm_agent_harness.toolkits.wiki.WikiStructure",
        lambda vault_path: SimpleNamespace(resolve_concept_file_path=lambda name: concept),
    )
    monkeypatch.setattr("app.services.wiki.vault.resolve_wiki_vault_path", lambda agent_id=None: tmp_path)

    part, consumed = await mention._wiki_concept_part("concept", 0)

    assert "body" in part
    assert consumed > 0


@pytest.mark.asyncio
async def test_wiki_concept_part_reports_a_read_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    class _Boom:
        def __init__(self, vault_path: object) -> None:
            raise RuntimeError("vault boom")

    monkeypatch.setattr("myrm_agent_harness.toolkits.wiki.WikiStructure", _Boom)

    part, consumed = await mention._wiki_concept_part("concept", 0)

    assert "read failed" in part
    assert consumed == 0


@pytest.mark.asyncio
async def test_prior_chat_part_reports_a_missing_chat(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.services.chat.chat_crud._ChatCrudMixin.get_chat_metadata", AsyncMock(return_value=None))

    part, consumed = await mention._prior_chat_part("chat-1", "@chat:chat-1", 0)

    assert "chat not found" in part
    assert consumed == 0


@pytest.mark.asyncio
async def test_prior_chat_part_reports_a_missing_recall_index(monkeypatch: pytest.MonkeyPatch) -> None:
    chat = SimpleNamespace(is_incognito=False, source="telegram", title="T")
    monkeypatch.setattr("app.services.chat.chat_crud._ChatCrudMixin.get_chat_metadata", AsyncMock(return_value=chat))
    monkeypatch.setattr(mention_prior_chat, "_load_prior_chat_document", AsyncMock(return_value=None))
    monkeypatch.setattr("app.database.repositories.uow.UnitOfWork", _NoSessionUow)

    part, consumed = await mention._prior_chat_part("chat-1", "@chat:chat-1", 0)

    assert "recall index unavailable" in part
    assert consumed == 0


@pytest.mark.asyncio
async def test_prior_chat_part_reports_an_excluded_chat(monkeypatch: pytest.MonkeyPatch) -> None:
    chat = SimpleNamespace(is_incognito=False, source="telegram", title="T")
    row = SimpleNamespace(is_excluded=True, title="T", summary="", snippet="")
    monkeypatch.setattr("app.services.chat.chat_crud._ChatCrudMixin.get_chat_metadata", AsyncMock(return_value=chat))
    monkeypatch.setattr(mention_prior_chat, "_load_prior_chat_document", AsyncMock(return_value=row))

    part, consumed = await mention._prior_chat_part("chat-1", "@chat:chat-1", 0)

    assert "excluded from recall" in part
    assert consumed == 0


@pytest.mark.asyncio
async def test_prior_chat_part_inlines_summary_and_snippet(monkeypatch: pytest.MonkeyPatch) -> None:
    chat = SimpleNamespace(is_incognito=False, source="telegram", title="T")
    row = SimpleNamespace(is_excluded=False, title="T", summary="sum", snippet="snip")
    monkeypatch.setattr("app.services.chat.chat_crud._ChatCrudMixin.get_chat_metadata", AsyncMock(return_value=chat))
    monkeypatch.setattr(mention_prior_chat, "_load_prior_chat_document", AsyncMock(return_value=row))

    part, consumed = await mention._prior_chat_part("chat-1", "@chat:chat-1", 0)

    assert "summary: sum" in part
    assert "snippet: snip" in part
    assert consumed > 0


@pytest.mark.asyncio
async def test_prior_chat_part_reports_context_too_large(monkeypatch: pytest.MonkeyPatch) -> None:
    chat = SimpleNamespace(is_incognito=False, source="telegram", title="T")
    row = SimpleNamespace(is_excluded=False, title="T", summary="sum", snippet="snip")
    monkeypatch.setattr("app.services.chat.chat_crud._ChatCrudMixin.get_chat_metadata", AsyncMock(return_value=chat))
    monkeypatch.setattr(mention_prior_chat, "_load_prior_chat_document", AsyncMock(return_value=row))
    monkeypatch.setattr(mention_prior_chat, "_can_inline", lambda *args: False)

    part, consumed = await mention._prior_chat_part("chat-1", "@chat:chat-1", 0)

    assert "Context too large" in part
    assert consumed == 0


@pytest.mark.asyncio
async def test_prior_chat_part_refuses_an_incognito_web_chat(monkeypatch: pytest.MonkeyPatch) -> None:
    chat = SimpleNamespace(is_incognito=True, source="web", title="T")
    monkeypatch.setattr("app.services.chat.chat_crud._ChatCrudMixin.get_chat_metadata", AsyncMock(return_value=chat))

    part, _consumed = await mention._prior_chat_part("chat-1", "@chat:chat-1", 0)

    assert "incognito chats cannot be referenced" in part


@pytest.mark.asyncio
async def test_prior_chat_part_rebuilds_the_recall_index_once(monkeypatch: pytest.MonkeyPatch) -> None:
    chat = SimpleNamespace(is_incognito=False, source="telegram", title="T")
    row = SimpleNamespace(is_excluded=False, title="T", summary="sum", snippet="snip")
    rebuild = AsyncMock()
    lookups = AsyncMock(side_effect=[None, row])

    class _Uow:
        session = SimpleNamespace()

        async def __aenter__(self) -> "_Uow":
            return self

        async def __aexit__(self, *args: object) -> bool:
            return False

    monkeypatch.setattr("app.services.chat.chat_crud._ChatCrudMixin.get_chat_metadata", AsyncMock(return_value=chat))
    monkeypatch.setattr("app.database.repositories.uow.UnitOfWork", _Uow)
    monkeypatch.setattr(
        "app.database.repositories.conversation_recall.lookup_repo.ConversationRecallLookupRepository.fetch_prior_chat_document",
        lookups,
    )
    monkeypatch.setattr(
        "app.services.chat.conversation_recall_index_service.ConversationRecallIndexService.rebuild_chat",
        rebuild,
    )

    part, consumed = await mention._prior_chat_part("chat-1", "@chat:chat-1", 0)

    rebuild.assert_awaited_once()
    assert consumed > 0
    assert "summary: sum" in part


@pytest.mark.asyncio
async def test_load_prior_chat_document_returns_none_without_a_session(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.database.repositories.uow.UnitOfWork", _NoSessionUow)

    assert await mention._load_prior_chat_document("chat-1") is None
