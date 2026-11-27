"""Indexing the images of a vault: which captions are taken, what is skipped or failed, and how a hybrid search finds them."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from myrm_agent_harness.toolkits.wiki.core.config import WikiConfig
from myrm_agent_harness.toolkits.wiki.core.structure import WikiStructure
from myrm_agent_harness.toolkits.wiki.retrieval.asset_index import WikiAssetIndexer

_LEXICAL = WikiConfig(enable_asset_index=True, enable_hybrid_search=False)
_HYBRID = WikiConfig(enable_asset_index=True, enable_hybrid_search=True)
_UPSERT_VECTORS = "myrm_agent_harness.toolkits.wiki.retrieval.asset_index.upsert_text_vectors"


class _Captions:
    """Captions by file name; a name mapped to an exception raises it, an unknown name has no caption text."""

    def __init__(self, captions: dict[str, str | Exception]) -> None:
        self._captions = captions

    async def caption_file(self, path: Path) -> str:
        caption = self._captions.get(path.name, "")
        if isinstance(caption, Exception):
            raise caption
        return caption


@pytest.fixture
def structure(tmp_path: Path) -> WikiStructure:
    structure = WikiStructure(tmp_path / "vault")
    structure.ensure_structure()
    return structure


@pytest.fixture
def assets(structure: WikiStructure) -> Path:
    assets = structure.wiki_dir / "assets"
    assets.mkdir(parents=True, exist_ok=True)
    return assets


def _image(assets: Path, name: str, payload: bytes = b"png") -> Path:
    path = assets / name
    path.write_bytes(payload)
    return path


def _indexer(
    structure: WikiStructure, captions: dict[str, str | Exception], config: WikiConfig = _LEXICAL
) -> WikiAssetIndexer:
    return WikiAssetIndexer(structure, config, caption_provider=_Captions(captions))


def test_an_image_is_referenced_by_every_page_that_embeds_it(structure: WikiStructure, assets: Path) -> None:
    structure.get_concept_file_path("zebra").write_text("![herd](../assets/herd.png)", encoding="utf-8")
    (structure.raw_dir / "docs").mkdir()
    (structure.raw_dir / "docs" / "note.md").write_text("![herd](herd.png) ![river](river.png)", encoding="utf-8")
    unreadable = structure.get_concept_file_path("hidden")
    unreadable.write_text("![herd](herd.png)", encoding="utf-8")
    unreadable.chmod(0)

    try:
        references = _indexer(structure, {}).scan_image_references()
    finally:
        unreadable.chmod(0o644)

    assert references == {"herd.png": ["docs/note.md", "zebra"], "river.png": ["docs/note.md"]}


def test_a_vault_without_a_raw_directory_has_references_from_its_pages_only(structure: WikiStructure) -> None:
    structure.get_concept_file_path("zebra").write_text("![herd](herd.png)", encoding="utf-8")
    structure.raw_dir.rmdir()

    assert _indexer(structure, {}).scan_image_references() == {"herd.png": ["zebra"]}


async def test_stats_count_indexed_failed_and_waiting_images(structure: WikiStructure, assets: Path) -> None:
    indexer = _indexer(structure, {"a.png": "A zebra", "b.png": ""})
    for name in ("a.png", "b.png", "c.png"):
        _image(assets, name)
    (assets / "notes.txt").write_text("not an image", encoding="utf-8")
    await indexer.index_file(assets / "a.png")
    await indexer.index_file(assets / "b.png")

    stats = indexer.get_stats()

    assert (stats.indexed, stats.failed, stats.pending, stats.total_files) == (1, 1, 1, 3)


async def test_a_vault_without_an_assets_directory_has_no_images(structure: WikiStructure) -> None:
    assert _indexer(structure, {}).get_stats().total_files == 0


@pytest.mark.parametrize("name", ["notes.txt", "scan.pdf"])
async def test_a_file_that_is_not_an_image_is_not_indexed(structure: WikiStructure, assets: Path, name: str) -> None:
    path = _image(assets, name)

    assert await _indexer(structure, {name: "text"}).index_file(path) is False


async def test_nothing_is_indexed_without_the_switch_or_a_caption_provider(
    structure: WikiStructure, assets: Path
) -> None:
    path = _image(assets, "a.png")
    off = WikiAssetIndexer(structure, WikiConfig(enable_asset_index=False), caption_provider=_Captions({"a.png": "x"}))
    blind = WikiAssetIndexer(structure, _LEXICAL)

    assert await off.index_file(path) is False
    assert await blind.index_file(path) is False
    assert (await off.index_all()).indexed == 0
    assert (await blind.index_all()).indexed == 0


async def test_a_failing_or_empty_caption_marks_the_image_failed(structure: WikiStructure, assets: Path) -> None:
    indexer = _indexer(structure, {"boom.png": RuntimeError("vision down"), "blank.png": "  "})

    assert await indexer.index_file(_image(assets, "boom.png")) is False
    assert await indexer.index_file(_image(assets, "blank.png")) is False

    assert indexer.get_stats().failed == 2
    assert await indexer.search("vision") == []


async def test_an_unchanged_indexed_image_is_not_captioned_again(structure: WikiStructure, assets: Path) -> None:
    indexer = _indexer(structure, {"a.png": "A zebra"})
    image = _image(assets, "a.png")

    assert await indexer.index_file(image) is True
    assert await indexer.index_file(image) is False


async def test_indexing_the_vault_counts_new_skipped_and_failed_images_and_forgets_deleted_ones(
    structure: WikiStructure, assets: Path
) -> None:
    structure.get_concept_file_path("zebra").write_text("![herd](herd.png)", encoding="utf-8")
    indexer = _indexer(structure, {"herd.png": "A migrating herd", "gone.png": "A river"})
    gone = _image(assets, "gone.png")
    await indexer.index_file(gone)
    gone.unlink()
    _image(assets, "herd.png")
    _image(assets, "blank.png")

    first = await indexer.index_all()
    second = await indexer.index_all()

    assert (first.indexed, first.skipped, first.failed) == (1, 0, 1)
    assert (second.indexed, second.skipped, second.failed) == (0, 1, 1)
    assert [(hit.filename, hit.source_concepts) for hit in await indexer.search("herd")] == [("herd.png", ("zebra",))]
    assert await indexer.search("river") == []


async def test_a_search_ignores_a_blank_question_and_a_switched_off_index(
    structure: WikiStructure, assets: Path
) -> None:
    indexer = _indexer(structure, {"a.png": "A zebra"})
    await indexer.index_file(_image(assets, "a.png"))
    off = WikiAssetIndexer(structure, WikiConfig(enable_asset_index=False))

    assert await indexer.search("  ") == []
    assert await indexer.search("'\"") == []
    assert await off.search("zebra") == []


async def test_unreadable_provenance_in_the_index_leaves_the_hit_without_pages(
    structure: WikiStructure, assets: Path
) -> None:
    indexer = _indexer(structure, {"a.png": "A zebra"})
    await indexer.index_file(_image(assets, "a.png"))
    with closing(sqlite3.connect(indexer.db_path)) as conn:
        conn.execute("UPDATE wiki_assets_meta SET source_concepts = 'not json'")
        conn.commit()

    assert [hit.source_concepts for hit in await indexer.search("zebra")] == [()]


def _vector_hit(filename: str, score: float) -> SimpleNamespace:
    return SimpleNamespace(document=SimpleNamespace(id=filename, metadata={"filename": filename}), score=score)


def _hybrid(structure: WikiStructure, vector: MagicMock) -> WikiAssetIndexer:
    embedding = AsyncMock(embed=AsyncMock(return_value=[0.1, 0.2]))
    return WikiAssetIndexer(
        structure, _HYBRID, vector_store=vector, embedding=embedding, caption_provider=_Captions({"a.png": "A zebra"})
    )


async def test_a_hybrid_index_stores_the_caption_vector_and_finds_it_by_vector_and_text(
    structure: WikiStructure, assets: Path
) -> None:
    vector = AsyncMock(search=AsyncMock(return_value=[_vector_hit("a.png", 0.9)]))
    indexer = _hybrid(structure, vector)

    with patch(_UPSERT_VECTORS, AsyncMock()) as upsert:
        await indexer.index_file(_image(assets, "a.png"), provenance=["zebra"])

    upsert.assert_awaited_once()
    vector.ensure_collection.assert_awaited_once_with("wiki_assets", 2)
    assert [hit.filename for hit in await indexer.search("zebra")] == ["a.png"]
    assert [hit.filename for hit in await indexer.search("giraffe")] == ["a.png"]


async def test_a_failing_vector_search_leaves_the_text_hits(structure: WikiStructure, assets: Path) -> None:
    vector = AsyncMock(search=AsyncMock(side_effect=RuntimeError("vector store down")))
    indexer = _hybrid(structure, vector)
    with patch(_UPSERT_VECTORS, AsyncMock()):
        await indexer.index_file(_image(assets, "a.png"))

    assert [hit.filename for hit in await indexer.search("zebra")] == ["a.png"]


async def test_the_collection_is_created_when_the_store_only_offers_create(
    structure: WikiStructure, assets: Path
) -> None:
    vector = MagicMock(spec=["create_collection", "collection_exists", "search"])
    vector.collection_exists = AsyncMock(return_value=False)
    vector.create_collection = AsyncMock()
    vector.search = AsyncMock(return_value=[])
    indexer = _hybrid(structure, vector)
    with patch(_UPSERT_VECTORS, AsyncMock()):
        await indexer.index_file(_image(assets, "a.png"))

    vector.create_collection.assert_awaited_once_with("wiki_assets", 2)


async def test_a_collection_that_cannot_be_prepared_does_not_stop_indexing(
    structure: WikiStructure, assets: Path
) -> None:
    vector = AsyncMock(
        ensure_collection=AsyncMock(side_effect=RuntimeError("store down")), search=AsyncMock(return_value=[])
    )
    indexer = _hybrid(structure, vector)
    with patch(_UPSERT_VECTORS, AsyncMock()):
        indexed = await indexer.index_file(_image(assets, "a.png"))

    assert indexed is True
    assert [hit.filename for hit in await indexer.search("zebra")] == ["a.png"]


async def test_deleting_an_image_removes_its_vector_too(structure: WikiStructure, assets: Path) -> None:
    vector = AsyncMock(search=AsyncMock(return_value=[]))
    indexer = _hybrid(structure, vector)
    with patch(_UPSERT_VECTORS, AsyncMock()):
        await indexer.index_file(_image(assets, "a.png"))

    await indexer.delete_file("a.png")

    vector.delete.assert_awaited_once_with("wiki_assets", [indexer._asset_to_uuid("a.png")])
    assert await indexer.search("zebra") == []
