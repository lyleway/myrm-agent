"""A pending draft is applied only to the page it was written against.

Approving a draft replaces the whole page, so an edit made after the draft was written would vanish without
a trace. The draft therefore records the page it was written against, and approval compares it under the
lock the apply service holds across its own read and write.
"""

from __future__ import annotations

import asyncio
import sqlite3
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from myrm_agent_harness.toolkits.wiki.core.config import WikiCompileConfig
from myrm_agent_harness.toolkits.wiki.core.structure import WikiStructure
from myrm_agent_harness.toolkits.wiki.core.types import ConceptInfo
from myrm_agent_harness.toolkits.wiki.pipeline.apply.service import apply_wiki_mutation
from myrm_agent_harness.toolkits.wiki.pipeline.apply.types import WikiApplyOp, WikiApplyRequest
from myrm_agent_harness.toolkits.wiki.pipeline.chat_compound import (
    ChatCompoundRequest,
    ChatCompoundTrustContext,
    stage_chat_compound,
)
from myrm_agent_harness.toolkits.wiki.pipeline.contradiction_synthesis.service import run_contradiction_synthesis_pass
from myrm_agent_harness.toolkits.wiki.pipeline.contradiction_synthesis.writer import build_evolution_concept_path
from myrm_agent_harness.toolkits.wiki.pipeline.pending import WikiPendingEditsManager
from myrm_agent_harness.toolkits.wiki.pipeline.publication import (
    PageChangedSinceDraftError,
    read_page_fingerprint,
    vault_lock,
)
from tests.toolkits.wiki.pending_base_support import (
    CONCEPT,
    TOPIC,
    generating_llm,
    make_compiler,
    make_indexer,
    page,
    page_text,
    pending_ids,
    publish,
    stage_over_current_page,
)


@pytest.fixture
def structure(tmp_path: Path) -> WikiStructure:
    wiki = WikiStructure(tmp_path)
    wiki.ensure_structure()
    return wiki


@pytest.fixture
def indexer() -> AsyncMock:
    return make_indexer()


@pytest.fixture
def manager(structure: WikiStructure, indexer: AsyncMock) -> WikiPendingEditsManager:
    return WikiPendingEditsManager(structure, indexer=indexer)


@pytest.mark.asyncio
async def test_approve_refuses_a_page_edited_after_the_draft_was_staged(
    structure: WikiStructure, indexer: AsyncMock, manager: WikiPendingEditsManager
) -> None:
    await publish(structure, indexer, "version zero")
    edit_id = await stage_over_current_page(manager, structure, "draft")
    await publish(structure, indexer, "newer human edit")
    edited = page_text(structure)

    with pytest.raises(PageChangedSinceDraftError):
        await manager.approve_edit(edit_id)

    assert page_text(structure) == edited
    assert pending_ids(manager) == [edit_id]


@pytest.mark.asyncio
async def test_approve_applies_a_draft_over_the_unchanged_page(
    structure: WikiStructure, indexer: AsyncMock, manager: WikiPendingEditsManager
) -> None:
    await publish(structure, indexer, "version zero")
    edit_id = await stage_over_current_page(manager, structure, "draft")

    assert await manager.approve_edit(edit_id) is True

    assert "draft" in page_text(structure)
    assert pending_ids(manager) == []


@pytest.mark.asyncio
async def test_a_draft_for_a_new_page_is_refused_once_the_page_exists(
    structure: WikiStructure, indexer: AsyncMock, manager: WikiPendingEditsManager
) -> None:
    edit_id = await stage_over_current_page(manager, structure, "draft")
    await publish(structure, indexer, "created meanwhile")
    created = page_text(structure)

    with pytest.raises(PageChangedSinceDraftError):
        await manager.approve_edit(edit_id)

    assert page_text(structure) == created


@pytest.mark.asyncio
async def test_a_draft_for_a_new_page_is_applied_while_the_page_is_absent(
    structure: WikiStructure, manager: WikiPendingEditsManager
) -> None:
    edit_id = await stage_over_current_page(manager, structure, "draft")

    assert await manager.approve_edit(edit_id) is True

    assert "draft" in page_text(structure)


@pytest.mark.asyncio
async def test_approve_refuses_a_page_deleted_after_the_draft_was_staged(
    structure: WikiStructure, indexer: AsyncMock, manager: WikiPendingEditsManager
) -> None:
    await publish(structure, indexer, "version zero")
    edit_id = await stage_over_current_page(manager, structure, "draft")
    structure.get_concept_file_path(TOPIC).unlink()

    with pytest.raises(PageChangedSinceDraftError):
        await manager.approve_edit(edit_id)

    assert not structure.get_concept_file_path(TOPIC).exists()


@pytest.mark.asyncio
async def test_a_draft_without_a_recorded_base_is_refused_over_an_existing_page(
    structure: WikiStructure, indexer: AsyncMock, manager: WikiPendingEditsManager
) -> None:
    await publish(structure, indexer, "version zero")
    edit_id = manager.add_pending_edit(TOPIC, page("draft"))

    with pytest.raises(PageChangedSinceDraftError):
        await manager.approve_edit(edit_id)


def test_a_queue_written_before_the_base_column_gets_the_column_and_keeps_its_rows(structure: WikiStructure) -> None:
    db_path = structure.base_dir / ".pending_edits.db"
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE pending_edits (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                concept_name TEXT NOT NULL,
                proposed_content TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                provenance TEXT
            )
            """
        )
        conn.execute("INSERT INTO pending_edits (concept_name, proposed_content) VALUES ('Old', 'draft')")
    conn.close()

    [edit] = WikiPendingEditsManager(structure).get_pending_edits()

    assert (edit["concept_name"], edit["base_fingerprint"]) == ("Old", None)


@pytest.mark.asyncio
async def test_approve_compares_the_page_inside_the_vault_lock(
    structure: WikiStructure, indexer: AsyncMock, manager: WikiPendingEditsManager
) -> None:
    await publish(structure, indexer, "version zero")
    edit_id = await stage_over_current_page(manager, structure, "draft")

    async with vault_lock(structure.base_dir):
        approval = asyncio.create_task(manager.approve_edit(edit_id))
        await asyncio.sleep(0.05)
        assert not approval.done()
        structure.get_concept_file_path(TOPIC).write_text(page("edit landing under the lock"), encoding="utf-8")

    with pytest.raises(PageChangedSinceDraftError):
        await approval
    assert "edit landing under the lock" in page_text(structure)


@pytest.mark.asyncio
async def test_a_second_approval_of_the_same_draft_finds_it_already_approved(
    structure: WikiStructure, indexer: AsyncMock, manager: WikiPendingEditsManager
) -> None:
    await publish(structure, indexer, "version zero")
    edit_id = await stage_over_current_page(manager, structure, "draft")

    async def yield_to_the_loop(*_args: object) -> None:
        await asyncio.sleep(0)

    # While the first approval awaits the index, the second one is already running.
    indexer.upsert.side_effect = yield_to_the_loop
    first, second = await asyncio.gather(manager.approve_edit(edit_id), manager.approve_edit(edit_id))

    assert (first, second) == (True, False)
    assert "draft" in page_text(structure)


@pytest.mark.asyncio
async def test_the_apply_service_waits_for_the_vault_lock_that_approval_takes(
    structure: WikiStructure, indexer: AsyncMock
) -> None:
    await publish(structure, indexer, "version zero")
    request = WikiApplyRequest(op=WikiApplyOp.APPEND_TIMELINE, concept_name=TOPIC, timeline_entry="agent note")

    async with vault_lock(structure.base_dir):
        apply_task = asyncio.create_task(apply_wiki_mutation(structure, indexer, request, caller="agent"))
        await asyncio.sleep(0.05)
        assert not apply_task.done()

    assert (await apply_task).staged_for_review is True


@pytest.mark.asyncio
async def test_an_agent_draft_is_refused_after_a_human_edit_of_the_page(
    structure: WikiStructure, indexer: AsyncMock, manager: WikiPendingEditsManager
) -> None:
    await publish(structure, indexer, "version zero")
    staged = await apply_wiki_mutation(
        structure,
        indexer,
        WikiApplyRequest(op=WikiApplyOp.APPEND_TIMELINE, concept_name=TOPIC, timeline_entry="agent note"),
        caller="agent",
    )
    await apply_wiki_mutation(
        structure,
        indexer,
        WikiApplyRequest(op=WikiApplyOp.REPLACE_FULL_DOCUMENT, concept_name=TOPIC, content=page("human rewrite")),
        caller="settings",
    )
    assert staged.pending_edit_id is not None

    with pytest.raises(PageChangedSinceDraftError):
        await manager.approve_edit(staged.pending_edit_id)

    assert "human rewrite" in page_text(structure)


@pytest.mark.asyncio
async def test_an_agent_draft_over_the_unchanged_page_is_approvable(
    structure: WikiStructure, indexer: AsyncMock, manager: WikiPendingEditsManager
) -> None:
    await publish(structure, indexer, "version zero")
    staged = await apply_wiki_mutation(
        structure,
        indexer,
        WikiApplyRequest(op=WikiApplyOp.APPEND_TIMELINE, concept_name=TOPIC, timeline_entry="agent note"),
        caller="agent",
    )
    assert staged.pending_edit_id is not None

    assert await manager.approve_edit(staged.pending_edit_id) is True

    assert "agent note" in page_text(structure)


@pytest.mark.asyncio
async def test_a_chat_compound_draft_is_bound_to_the_page_it_will_replace(
    structure: WikiStructure, indexer: AsyncMock, manager: WikiPendingEditsManager
) -> None:
    await publish(structure, indexer, "version zero", name="Sessions/chat")
    request = ChatCompoundRequest(
        concept_name="Sessions/chat",
        user_question="question",
        assistant_answer="answer",
        source_chat="chat-1",
        source_message="message-1",
        trust=ChatCompoundTrustContext(has_knowledge_sources=True, has_verified_snapshot=True),
    )

    await stage_chat_compound(structure, indexer, manager, request)

    [edit] = manager.get_pending_edits()
    assert edit["base_fingerprint"] == read_page_fingerprint(structure, "Sessions/chat")
    assert await manager.approve_edit(edit["id"]) is True
    assert "answer" in page_text(structure, "Sessions/chat")


async def _stage_synthesis_over_an_existing_page(structure: WikiStructure, indexer: AsyncMock) -> str:
    """Run the synthesis pass for a conflict whose evolution page already exists; returns that page's name."""
    batch = [
        ConceptInfo(name="AI/Agent-A", definition="Agent is autonomous", related_concepts=["AI/Agent-B"]),
        ConceptInfo(name="AI/Agent-B", definition="Agent is a tool"),
    ]
    llm = MagicMock()
    llm.ainvoke = AsyncMock(
        return_value=MagicMock(
            content=(
                '{"is_factual_conflict": true, "confidence": 0.91, "topic": "Agent", '
                '"side_a": "autonomous", "side_b": "tool", "resolution_hint": "Pick one."}'
            )
        )
    )
    evolution_page = build_evolution_concept_path("Agent")
    await publish(structure, indexer, "older evolution page", name=evolution_page)

    result = await run_contradiction_synthesis_pass(llm, structure, WikiCompileConfig(), indexer, batch)

    assert result.synthesis_staged == 1
    return evolution_page


@pytest.mark.asyncio
async def test_a_synthesis_draft_over_the_unchanged_page_is_approvable(
    structure: WikiStructure, indexer: AsyncMock, manager: WikiPendingEditsManager
) -> None:
    evolution_page = await _stage_synthesis_over_an_existing_page(structure, indexer)

    assert await manager.approve_edit(pending_ids(manager)[0]) is True

    assert "Pick one." in page_text(structure, evolution_page)


@pytest.mark.asyncio
async def test_a_synthesis_draft_is_refused_after_the_page_it_replaces_was_edited(
    structure: WikiStructure, indexer: AsyncMock, manager: WikiPendingEditsManager
) -> None:
    evolution_page = await _stage_synthesis_over_an_existing_page(structure, indexer)
    await publish(structure, indexer, "human edit of the evolution page", name=evolution_page)

    with pytest.raises(PageChangedSinceDraftError):
        await manager.approve_edit(pending_ids(manager)[0])

    assert "human edit of the evolution page" in page_text(structure, evolution_page)


@pytest.mark.asyncio
async def test_an_edit_saved_while_the_article_is_generated_blocks_its_draft(
    structure: WikiStructure, indexer: AsyncMock, manager: WikiPendingEditsManager
) -> None:
    await publish(structure, indexer, "version zero")
    compiler = make_compiler(generating_llm(structure, "edit during generation"), structure, indexer)

    assert await compiler._generate_article(CONCEPT) == "pending"

    with pytest.raises(PageChangedSinceDraftError):
        await manager.approve_edit(pending_ids(manager)[0])
    assert "edit during generation" in page_text(structure)
