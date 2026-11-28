"""What a question's answer is built from: page text within the context budget, directory summaries, and image hits."""

from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from langchain_core.messages import AIMessage

from myrm_agent_harness.toolkits.wiki.core.config import WikiConfig, WikiQueryConfig
from myrm_agent_harness.toolkits.wiki.core.structure import WikiStructure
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

    context, snippets = await engine._load_articles_context([page], [], WikiQueryConfig(max_context_chars=500))

    assert context.endswith("[... truncated by context budget]")
    assert len(context) < 600
    assert [snippet.article_name for snippet in snippets] == ["long-page"]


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
