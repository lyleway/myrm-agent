"""What a question's answer is built from: page text within the context budget, directory summaries, and image hits.

The retrieved pages an answer was not built from are reported as coverage next to it, so a gap reads as "not read", not
as "not in the vault"; the answer itself holds page text only.
"""

import logging
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from langchain_core.messages import AIMessage

from myrm_agent_harness.toolkits.wiki.core.config import WikiConfig, WikiQueryConfig
from myrm_agent_harness.toolkits.wiki.core.structure import WikiStructure
from myrm_agent_harness.toolkits.wiki.core.types import WikiQueryCoverage
from myrm_agent_harness.toolkits.wiki.pipeline.cognitive_map.index_routing import IndexRouteEntry
from myrm_agent_harness.toolkits.wiki.retrieval.asset_index import AssetSearchHit
from myrm_agent_harness.toolkits.wiki.retrieval.query import WikiQueryEngine
from myrm_agent_harness.toolkits.wiki.retrieval.query.base import WikiQueryBase

_PAGE = "---\npublish_status: published\n---\n## Compiled Truth\n{text}\n"


def _engine(structure: WikiStructure) -> WikiQueryEngine:
    llm = AsyncMock()
    llm.ainvoke.return_value = AIMessage(content="answer")
    return WikiQueryEngine(llm=llm, structure=structure, config=WikiConfig())


@pytest.fixture
def structure(tmp_path: Path) -> WikiStructure:
    structure = WikiStructure(tmp_path / "vault", public_dirs=[tmp_path / "shared"])
    structure.ensure_structure()
    return structure


@pytest.fixture
def engine(structure: WikiStructure) -> WikiQueryEngine:
    return _engine(structure)


def _write(structure: WikiStructure, name: str, text: str) -> Path:
    path = structure.get_concept_file_path(name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_PAGE.format(text=text), encoding="utf-8")
    return path


def _asset_hits(*hits: AssetSearchHit) -> AsyncMock:
    return AsyncMock(search=AsyncMock(return_value=list(hits)))


@pytest.mark.asyncio
async def test_a_page_longer_than_the_context_budget_is_cut_at_a_word_and_marked(
    structure: WikiStructure, engine: WikiQueryEngine
) -> None:
    page = _write(structure, "long-page", "zebra " * 400)

    context, snippets, _coverage = await engine._load_articles_context(
        [page], [], WikiQueryConfig(max_context_chars=500)
    )

    assert context.endswith("[... truncated by context budget]")
    assert len(context) < 600
    assert [snippet.article_name for snippet in snippets] == ["long-page"]


@pytest.mark.asyncio
async def test_retrieved_pages_beyond_the_article_limit_are_reported_as_unread(
    structure: WikiStructure, engine: WikiQueryEngine
) -> None:
    pages = [_write(structure, f"herd-{index}", "zebra") for index in range(5)]

    context, snippets, coverage = await engine._load_articles_context(pages, [], WikiQueryConfig(max_full_articles=3))

    assert [snippet.article_name for snippet in snippets] == ["herd-0", "herd-1", "herd-2"]
    assert coverage == WikiQueryCoverage(read=3, unread_pages=("herd-3", "herd-4"))
    assert "herd-3" not in context


@pytest.mark.asyncio
async def test_retrieved_pages_the_context_budget_leaves_no_room_for_are_reported_as_unread(
    structure: WikiStructure, engine: WikiQueryEngine
) -> None:
    pages = [
        _write(structure, "wide", "zebra " * 400),
        _write(structure, "narrow-a", "ox"),
        _write(structure, "narrow-b", "ox"),
    ]

    context, snippets, coverage = await engine._load_articles_context(pages, [], WikiQueryConfig(max_context_chars=500))

    assert "[... truncated by context budget]" in context
    assert [snippet.article_name for snippet in snippets] == ["wide"]
    assert coverage == WikiQueryCoverage(read=1, unread_pages=("narrow-a", "narrow-b"))


@pytest.mark.asyncio
async def test_retrieved_pages_the_index_block_leaves_no_room_for_are_reported_as_unread(
    structure: WikiStructure, engine: WikiQueryEngine
) -> None:
    pages = [_write(structure, "herd-0", "zebra"), _write(structure, "herd-1", "zebra")]
    index_matches = [(IndexRouteEntry(link_name="herds", summary="zebra " * 120), 1.0)]

    _context, snippets, coverage = await engine._load_articles_context(
        pages, index_matches, WikiQueryConfig(max_context_chars=500)
    )

    assert [snippet.article_name for snippet in snippets] == ["index"]
    assert coverage == WikiQueryCoverage(read=0, unread_pages=("herd-0", "herd-1"))


@pytest.mark.asyncio
async def test_a_context_that_read_every_retrieved_page_reports_none_unread(
    structure: WikiStructure, engine: WikiQueryEngine
) -> None:
    pages = [_write(structure, "herd-0", "zebra"), _write(structure, "herd-1", "zebra")]

    _context, _snippets, coverage = await engine._load_articles_context(pages, [], WikiQueryConfig(max_full_articles=3))

    assert coverage == WikiQueryCoverage(read=2)


@pytest.mark.asyncio
async def test_the_coverage_names_every_unread_page(structure: WikiStructure, engine: WikiQueryEngine) -> None:
    pages = [_write(structure, f"herd-{index:02d}", "zebra") for index in range(12)]

    _context, _snippets, coverage = await engine._load_articles_context(pages, [], WikiQueryConfig(max_full_articles=1))

    assert coverage.read == 1
    assert coverage.retrieved == 12
    assert coverage.unread_pages == tuple(f"herd-{index:02d}" for index in range(1, 12))


@pytest.mark.asyncio
async def test_a_retrieved_page_that_cannot_be_read_is_reported_as_unread(
    structure: WikiStructure, engine: WikiQueryEngine
) -> None:
    missing = structure.get_concept_file_path("gone")
    readable = _write(structure, "herd", "zebra")

    _context, snippets, coverage = await engine._load_articles_context([missing, readable], [], WikiQueryConfig())

    assert [snippet.article_name for snippet in snippets] == ["herd"]
    assert coverage == WikiQueryCoverage(read=1, unread_pages=("gone",))


@pytest.mark.asyncio
async def test_the_number_of_unread_pages_is_logged(
    structure: WikiStructure, engine: WikiQueryEngine, caplog: pytest.LogCaptureFixture
) -> None:
    pages = [_write(structure, f"herd-{index}", "zebra") for index in range(5)]

    with caplog.at_level(logging.INFO, logger="myrm_agent_harness.toolkits.wiki.retrieval.query.loading"):
        await engine._load_articles_context(pages, [], WikiQueryConfig(max_full_articles=3))

    assert "wiki_query_pages_unread=2 loaded=3" in caplog.text


@pytest.mark.asyncio
async def test_every_page_a_question_retrieved_is_either_read_or_reported_as_unread(
    structure: WikiStructure, engine: WikiQueryEngine
) -> None:
    for index in range(5):
        page = _write(structure, f"zebra-herd-{index}", f"Zebras migrate in herd {index}.")
        await engine._indexer.upsert(f"zebra-herd-{index}", page.read_text(encoding="utf-8"))

    result = await engine.query("zebra herds")

    retrieved = {Path(article).stem for article in result.related_articles}
    read = {
        snippet.article_name
        for snippet in result.source_snippets
        if snippet.level == "L2" and snippet.hit_kind == "concept"
    }
    assert len(retrieved) == 5
    assert len(read) == 3
    assert result.coverage is not None
    assert result.coverage.read == 3
    assert set(result.coverage.unread_pages) == retrieved - read
    assert "not read" not in result.answer
    assert not any(name in result.answer for name in result.coverage.unread_pages)


@pytest.mark.asyncio
async def test_directory_summaries_of_pages_in_a_shared_directory_are_loaded(
    structure: WikiStructure, engine: WikiQueryEngine, tmp_path: Path
) -> None:
    shared_page = tmp_path / "shared" / "wiki" / "concepts" / "herds" / "zebra.md"
    stray_page = tmp_path / "elsewhere" / "giraffe.md"
    await engine._indexer.upsert_sidecar("herds", level=0, content="Herds abstract.")
    await engine._indexer.upsert_sidecar("herds", level=1, content="Herds overview.")

    parts, chars, snippets = engine._load_directory_sidecars([shared_page, stray_page])

    assert parts == ["# Directory herds (L0)\n\nHerds abstract.", "# Directory herds (L1)\n\nHerds overview."]
    assert chars == sum(len(part) for part in parts)
    assert [snippet.level for snippet in snippets] == ["L0", "L1"]


@pytest.mark.asyncio
async def test_only_the_configured_number_of_directories_gets_a_summary(
    structure: WikiStructure, engine: WikiQueryEngine
) -> None:
    await engine._indexer.upsert_sidecar("alpha", level=0, content="Alpha abstract.")
    await engine._indexer.upsert_sidecar("beta", level=0, content="Beta abstract.")
    pages = [_write(structure, "alpha/one", "x"), _write(structure, "beta/two", "y")]

    parts, _chars, _snippets = engine._load_directory_sidecars(pages, WikiQueryConfig(max_sidecar_directories=1))

    assert parts == ["# Directory alpha (L0)\n\nAlpha abstract."]


def test_a_page_of_a_shared_directory_is_named_by_its_path_below_that_directory(
    structure: WikiStructure, engine: WikiQueryEngine, tmp_path: Path
) -> None:
    assert engine._concept_name_from_path(tmp_path / "shared" / "wiki" / "concepts" / "herds" / "zebra.md") == (
        "herds/zebra"
    )
    assert engine._concept_name_from_path(tmp_path / "elsewhere" / "giraffe.md") == "giraffe"


def test_a_blank_name_normalizes_to_nothing_and_an_unknown_name_stays_as_given(engine: WikiQueryEngine) -> None:
    assert engine._normalize_concept_name("  ") == ""
    assert engine._normalize_concept_name("no\\such\\page") == "no/such/page"


def test_the_summary_files_of_the_vault_root_and_of_a_directory_have_their_own_source_paths() -> None:
    assert WikiStructure.DIRECTORY_ABSTRACT_FILENAME in WikiQueryEngine._sidecar_source_path("", level="L0")
    assert WikiQueryEngine._sidecar_source_path("", level="L0").startswith("/")
    assert WikiQueryEngine._sidecar_source_path("/herds/", level="L1") == (
        f"herds/{WikiStructure.DIRECTORY_OVERVIEW_FILENAME}"
    )


@pytest.mark.asyncio
async def test_a_question_with_only_image_hits_is_answered_from_the_images(
    engine: WikiQueryEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(engine, "_asset_indexer", _asset_hits(AssetSearchHit("zebra.png", "A zebra drinking", 0.9)))

    result = await engine.query("zebra drinking")

    assert "## Related images" in result.answer
    assert "A zebra drinking (wiki/assets/zebra.png)" in result.answer
    assert result.related_articles == []
    assert result.coverage is None
    assert [(snippet.hit_kind, snippet.article_name) for snippet in result.source_snippets] == [("asset", "zebra.png")]


@pytest.mark.asyncio
async def test_image_hits_are_added_to_the_pages_that_answer_the_question(
    structure: WikiStructure, engine: WikiQueryEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    page = _write(structure, "zebra-herd", "Zebras migrate in herds.")
    await engine._indexer.upsert("zebra-herd", page.read_text(encoding="utf-8"))
    hit = AssetSearchHit("herd.png", "A migrating herd", 0.8, source_concepts=("zebra-herd",))
    monkeypatch.setattr(engine, "_asset_indexer", _asset_hits(hit))

    result = await engine.query("zebra herds")

    assert [Path(article).stem for article in result.related_articles] == ["zebra-herd"]
    assert result.coverage == WikiQueryCoverage(read=1)
    assert "## Related images" in result.answer
    assert [snippet.article_name for snippet in result.source_snippets if snippet.hit_kind == "asset"] == ["zebra-herd"]


def test_the_query_base_leaves_the_hooks_of_its_mixins_to_them() -> None:
    base = object.__new__(WikiQueryBase)

    with pytest.raises(NotImplementedError):
        base._concept_name_from_path(Path("page.md"))
    with pytest.raises(NotImplementedError):
        base._normalize_concept_name("page")
    with pytest.raises(NotImplementedError):
        base._build_retrieval_trace(index_matches=[], seeds=[], sidecar_directories=[], article_paths=[])
