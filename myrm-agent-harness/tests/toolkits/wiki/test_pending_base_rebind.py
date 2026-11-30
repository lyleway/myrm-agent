"""A routine rewrite of a page does not take its pending drafts away; an edit of the page does.

The backlinks of a compile, the backlinks of an approved synthesis page, the links of link discovery and the
demotion of a stale page rewrite a page without changing what a draft was written from, so the drafts pending
for it follow the rewrite. A page somebody else edited stays refused.
"""

from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from myrm_agent_harness.toolkits.wiki.core.structure import WikiStructure
from myrm_agent_harness.toolkits.wiki.pipeline.contradiction_synthesis.types import ConceptPair, ConflictVerdict
from myrm_agent_harness.toolkits.wiki.pipeline.contradiction_synthesis.writer import build_synthesis_page
from myrm_agent_harness.toolkits.wiki.pipeline.pending import WikiPendingEditsManager
from myrm_agent_harness.toolkits.wiki.pipeline.publication import PageChangedSinceDraftError, read_page_fingerprint
from tests.toolkits.wiki.discovery_support import ScriptedLLM, make_linter, reply_for, write_page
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
async def test_a_compiled_draft_stays_approvable_after_the_backlinks_step_rewrites_its_page(
    structure: WikiStructure, indexer: AsyncMock, manager: WikiPendingEditsManager
) -> None:
    await publish(structure, indexer, "version zero")
    compiler = make_compiler(generating_llm(structure, None), structure, indexer)
    await compiler._generate_article(CONCEPT)

    assert await compiler._generate_backlinks([CONCEPT]) == 1
    assert "[[Beta]]" in page_text(structure)

    assert await manager.approve_edit(pending_ids(manager)[0]) is True
    assert "Generated from version zero." in page_text(structure)


@pytest.mark.asyncio
async def test_the_backlinks_step_does_not_bless_a_page_a_person_edited_before_it_ran(
    structure: WikiStructure, indexer: AsyncMock, manager: WikiPendingEditsManager
) -> None:
    await publish(structure, indexer, "version zero")
    compiler = make_compiler(generating_llm(structure, None), structure, indexer)
    await compiler._generate_article(CONCEPT)
    await publish(structure, indexer, "human edit before the backlinks step")

    assert await compiler._generate_backlinks([CONCEPT]) == 1

    with pytest.raises(PageChangedSinceDraftError):
        await manager.approve_edit(pending_ids(manager)[0])
    assert "human edit before the backlinks step" in page_text(structure)


@pytest.mark.asyncio
async def test_approving_a_synthesis_page_keeps_the_drafts_of_the_pages_it_links_approvable(
    structure: WikiStructure, indexer: AsyncMock, manager: WikiPendingEditsManager
) -> None:
    await publish(structure, indexer, "version zero", name="AI/Agent-A")
    await publish(structure, indexer, "version zero", name="AI/Agent-B")
    draft_id = await stage_over_current_page(manager, structure, "draft of A", name="AI/Agent-A")
    pair = ConceptPair(concept_a="AI/Agent-A", concept_b="AI/Agent-B", reason="related_concept")
    verdict = ConflictVerdict(
        is_factual_conflict=True,
        confidence=0.9,
        topic="Agent",
        side_a="autonomous",
        side_b="tool",
        resolution_hint="Pick one.",
    )
    synthesis_path, synthesis_content = build_synthesis_page(verdict, pair)
    synthesis_id = await manager.stage_pending_edit(
        synthesis_path,
        synthesis_content,
        base_fingerprint=read_page_fingerprint(structure, synthesis_path),
    )

    assert await manager.approve_edit(synthesis_id) is True
    assert f"[[{synthesis_path}]]" in page_text(structure, "AI/Agent-A")

    assert await manager.approve_edit(draft_id) is True
    assert "draft of A" in page_text(structure, "AI/Agent-A")


@pytest.mark.asyncio
async def test_link_discovery_keeps_a_pending_draft_approvable(
    structure: WikiStructure, manager: WikiPendingEditsManager
) -> None:
    write_page(structure, "alpha")
    write_page(structure, "beta")
    edit_id = await stage_over_current_page(manager, structure, "draft of alpha", name="alpha")
    linter = make_linter(ScriptedLLM(reply_for("alpha", '["beta"]')), structure)

    assert await linter._discover_connections() == 1
    assert "[[beta]]" in page_text(structure, "alpha")

    assert await manager.approve_edit(edit_id) is True
    assert "draft of alpha" in page_text(structure, "alpha")


@pytest.mark.asyncio
async def test_link_discovery_does_not_bless_a_page_a_person_edited_before_it_ran(
    structure: WikiStructure, manager: WikiPendingEditsManager
) -> None:
    write_page(structure, "alpha")
    write_page(structure, "beta")
    edit_id = await stage_over_current_page(manager, structure, "draft of alpha", name="alpha")
    write_page(structure, "alpha", body="human edit")
    linter = make_linter(ScriptedLLM(reply_for("alpha", '["beta"]')), structure)

    assert await linter._discover_connections() == 1

    with pytest.raises(PageChangedSinceDraftError):
        await manager.approve_edit(edit_id)
    assert "human edit" in page_text(structure, "alpha")


@pytest.mark.asyncio
async def test_staging_over_a_demoted_page_keeps_the_draft_approvable(
    structure: WikiStructure, indexer: AsyncMock, manager: WikiPendingEditsManager
) -> None:
    await publish(structure, indexer, "version zero")
    page_path = structure.get_concept_file_path(TOPIC)
    os.utime(page_path, (1_000, 1_000))
    structure.get_raw_file_path("topic.md").write_text("newer source", encoding="utf-8")

    edit_id = await manager.stage_pending_edit(
        TOPIC,
        page("draft"),
        base_fingerprint=read_page_fingerprint(structure, TOPIC),
        source_files=["topic.md"],
    )

    assert "publish_status: draft" in page_text(structure)
    assert await manager.approve_edit(edit_id) is True


@pytest.mark.asyncio
async def test_staging_does_not_re_bind_a_draft_whose_page_was_edited_before_the_demotion(
    structure: WikiStructure, indexer: AsyncMock, manager: WikiPendingEditsManager
) -> None:
    await publish(structure, indexer, "version zero")
    written_against = read_page_fingerprint(structure, TOPIC)
    await publish(structure, indexer, "edit before staging")
    page_path = structure.get_concept_file_path(TOPIC)
    os.utime(page_path, (1_000, 1_000))
    structure.get_raw_file_path("topic.md").write_text("newer source", encoding="utf-8")

    edit_id = await manager.stage_pending_edit(
        TOPIC, page("draft"), base_fingerprint=written_against, source_files=["topic.md"]
    )

    with pytest.raises(PageChangedSinceDraftError):
        await manager.approve_edit(edit_id)
    assert "edit before staging" in page_text(structure)
