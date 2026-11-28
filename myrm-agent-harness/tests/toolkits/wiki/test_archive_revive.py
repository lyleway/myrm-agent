"""Archiving takes a page out of the page index and reviving puts it back, so a query finds exactly the active pages."""

import logging
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from myrm_agent_harness.toolkits.wiki import WikiConfig, WikiStructure
from myrm_agent_harness.toolkits.wiki.retrieval.indexer import WikiIndexer

_NAME = "zebra-crossing"
_BODY = "# Zebra Crossing\n\n## Compiled Truth\nA zebra crossing lets pedestrians cross the road.\n"


@pytest.fixture
def structure(tmp_path: Path) -> WikiStructure:
    structure = WikiStructure(tmp_path)
    structure.ensure_structure()
    return structure


async def _found(indexer: WikiIndexer) -> list[str]:
    return [name for name, _score in await indexer.search("zebra")]


@pytest.mark.asyncio
async def test_a_revived_page_is_found_again_and_an_archived_page_is_not(structure: WikiStructure) -> None:
    indexer = WikiIndexer(structure, WikiConfig())
    structure.get_concept_file_path(_NAME).write_text(_BODY, encoding="utf-8")
    await indexer.upsert(_NAME, _BODY)
    assert await _found(indexer) == [_NAME]

    await structure.archive_concept_safe(_NAME, indexer=indexer)
    assert await _found(indexer) == []

    revived = await structure.revive_concept_safe(_NAME, indexer=indexer)
    assert revived.is_file()
    assert await _found(indexer) == [_NAME]


@pytest.mark.asyncio
async def test_reviving_without_an_indexer_only_moves_the_file(structure: WikiStructure) -> None:
    structure.get_concept_file_path(_NAME).write_text(_BODY, encoding="utf-8")
    await structure.archive_concept_safe(_NAME)
    assert not structure.get_concept_file_path(_NAME).exists()

    revived = await structure.revive_concept_safe(_NAME)

    assert revived == structure.get_concept_file_path(_NAME)
    assert revived.read_text(encoding="utf-8") == _BODY


@pytest.mark.asyncio
async def test_archiving_or_reviving_a_page_that_is_not_there_is_an_error(structure: WikiStructure) -> None:
    with pytest.raises(FileNotFoundError, match="Active concept not found"):
        await structure.archive_concept_safe(_NAME)
    with pytest.raises(FileNotFoundError, match="Archived concept not found"):
        await structure.revive_concept_safe(_NAME)


@pytest.mark.asyncio
async def test_archived_pages_are_listed_until_they_are_revived(structure: WikiStructure) -> None:
    assert structure.list_archived_concepts() == []
    structure.get_concept_file_path(_NAME).write_text(_BODY, encoding="utf-8")

    archived = await structure.archive_concept_safe(_NAME)
    assert structure.list_archived_concepts() == [archived]

    await structure.revive_concept_safe(_NAME)
    assert structure.list_archived_concepts() == []


@pytest.mark.asyncio
async def test_a_page_is_archived_even_when_the_index_cannot_forget_it(
    structure: WikiStructure, caplog: pytest.LogCaptureFixture
) -> None:
    structure.get_concept_file_path(_NAME).write_text(_BODY, encoding="utf-8")
    indexer = AsyncMock(delete=AsyncMock(side_effect=RuntimeError("index busy")))

    with caplog.at_level(logging.WARNING):
        archived = await structure.archive_concept_safe(_NAME, indexer=indexer)

    assert archived.is_file()
    assert not structure.get_concept_file_path(_NAME).exists()
    assert "Failed to unindex concept zebra-crossing" in caplog.text


@pytest.mark.asyncio
async def test_a_page_is_revived_even_when_the_index_cannot_take_it(
    structure: WikiStructure, caplog: pytest.LogCaptureFixture
) -> None:
    structure.get_concept_file_path(_NAME).write_text(_BODY, encoding="utf-8")
    await structure.archive_concept_safe(_NAME)
    indexer = AsyncMock(upsert=AsyncMock(side_effect=RuntimeError("index busy")))

    with caplog.at_level(logging.WARNING):
        revived = await structure.revive_concept_safe(_NAME, indexer=indexer)

    assert revived.read_text(encoding="utf-8") == _BODY
    assert "Failed to reindex revived concept zebra-crossing" in caplog.text


@pytest.mark.asyncio
async def test_deleting_a_folder_unindexes_its_pages_and_skips_directory_summaries(structure: WikiStructure) -> None:
    structure.get_concept_file_path("herds/zebra").write_text(_BODY, encoding="utf-8")
    structure.get_concept_file_path("herds/gnu").write_text(_BODY, encoding="utf-8")
    abstract, _overview = structure.get_directory_sidecar_paths("herds")
    abstract.write_text("summary", encoding="utf-8")
    indexer = AsyncMock()

    deleted = await structure.delete_folder_safe("herds", indexer)

    assert deleted == 2
    assert sorted(call.args[0] for call in indexer.delete.await_args_list) == ["herds/gnu", "herds/zebra"]
    assert not (structure.concepts_dir / "herds").exists()


@pytest.mark.asyncio
async def test_a_folder_is_deleted_even_when_the_index_cannot_forget_a_page(
    structure: WikiStructure, caplog: pytest.LogCaptureFixture
) -> None:
    structure.get_concept_file_path("herds/zebra").write_text(_BODY, encoding="utf-8")
    indexer = AsyncMock(delete=AsyncMock(side_effect=RuntimeError("index busy")))

    with caplog.at_level(logging.WARNING):
        deleted = await structure.delete_folder_safe("herds", indexer)

    assert deleted == 0
    assert not (structure.concepts_dir / "herds").exists()
    assert "Failed to unindex" in caplog.text


@pytest.mark.asyncio
async def test_deleting_a_folder_that_is_not_there_is_an_error(structure: WikiStructure) -> None:
    with pytest.raises(FileNotFoundError, match="Directory not found: herds"):
        await structure.delete_folder_safe("herds", AsyncMock())
