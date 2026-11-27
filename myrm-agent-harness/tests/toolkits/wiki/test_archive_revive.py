"""Archiving takes a page out of the page index and reviving puts it back, so a query finds exactly the active pages."""

from pathlib import Path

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
