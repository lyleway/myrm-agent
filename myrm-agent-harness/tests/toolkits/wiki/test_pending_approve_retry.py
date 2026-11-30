"""An approval that failed after it began writing the page can be retried.

The failed attempt may already have changed the page (the write landed and the index step failed, or the
write itself died half-way). That page differs from the one the draft was written against for a reason that
is the approval's own, so the retry must go through; a page somebody else edited stays refused.
"""

from __future__ import annotations

import asyncio
import errno
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from myrm_agent_harness.toolkits.wiki.core.structure import WikiStructure
from myrm_agent_harness.toolkits.wiki.pipeline.pending import WikiPendingEditsManager
from myrm_agent_harness.toolkits.wiki.pipeline.publication import PageChangedSinceDraftError
from tests.toolkits.wiki.pending_base_support import (
    TOPIC,
    make_indexer,
    page_text,
    pending_ids,
    publish,
    stage_over_current_page,
)

DRAFT_BODY = "## Compiled Truth\ndraft"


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
@pytest.mark.parametrize(
    "failure", [RuntimeError("index busy"), asyncio.CancelledError()], ids=["index-error", "cancelled"]
)
async def test_a_retry_goes_through_after_the_index_step_failed_behind_the_page_write(
    structure: WikiStructure,
    indexer: AsyncMock,
    manager: WikiPendingEditsManager,
    failure: BaseException,
) -> None:
    await publish(structure, indexer, "version zero")
    edit_id = await stage_over_current_page(manager, structure, "draft")
    indexer.upsert.side_effect = [failure, None]

    with pytest.raises(type(failure)):
        await manager.approve_edit(edit_id)
    assert DRAFT_BODY in page_text(structure)
    assert pending_ids(manager) == [edit_id]

    assert await manager.approve_edit(edit_id) is True
    assert DRAFT_BODY in page_text(structure)
    assert pending_ids(manager) == []


@pytest.mark.asyncio
async def test_a_retry_goes_through_after_the_page_write_died_half_way(
    structure: WikiStructure,
    indexer: AsyncMock,
    manager: WikiPendingEditsManager,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await publish(structure, indexer, "version zero")
    edit_id = await stage_over_current_page(manager, structure, "draft")
    target = structure.get_concept_file_path(TOPIC)
    real_write_text = Path.write_text
    armed = [True]

    def write_text_that_dies_once(
        self: Path,
        data: str,
        encoding: str | None = None,
        errors: str | None = None,
        newline: str | None = None,
    ) -> int:
        if self == target and armed[0]:
            armed[0] = False
            real_write_text(self, data[: len(data) // 2], encoding=encoding, errors=errors, newline=newline)
            raise OSError(errno.ENOSPC, "No space left on device")
        return real_write_text(self, data, encoding=encoding, errors=errors, newline=newline)

    monkeypatch.setattr(Path, "write_text", write_text_that_dies_once)

    with pytest.raises(OSError, match="No space left"):
        await manager.approve_edit(edit_id)
    assert "## Timeline" not in page_text(structure)
    assert pending_ids(manager) == [edit_id]

    assert await manager.approve_edit(edit_id) is True
    assert DRAFT_BODY in page_text(structure)
    assert "## Timeline" in page_text(structure)


@pytest.mark.asyncio
async def test_a_refused_approval_stays_refused_on_retry(
    structure: WikiStructure, indexer: AsyncMock, manager: WikiPendingEditsManager
) -> None:
    await publish(structure, indexer, "version zero")
    edit_id = await stage_over_current_page(manager, structure, "draft")
    await publish(structure, indexer, "newer human edit")

    for _attempt in range(2):
        with pytest.raises(PageChangedSinceDraftError):
            await manager.approve_edit(edit_id)

    assert "newer human edit" in page_text(structure)
    assert pending_ids(manager) == [edit_id]
