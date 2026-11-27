"""Where a question's candidate pages come from: the page index, directory sidecars, and the raw-claim fallback."""

from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from langchain_core.messages import AIMessage

from myrm_agent_harness.toolkits.wiki.core.config import WikiConfig, WikiQueryConfig
from myrm_agent_harness.toolkits.wiki.core.structure import WikiStructure
from myrm_agent_harness.toolkits.wiki.retrieval.query import WikiQueryEngine
from myrm_agent_harness.toolkits.wiki.retrieval.query.retrieval import _directory_prefix, _under

_BODY = "---\npublish_status: published\n---\n## Compiled Truth\n{text}\n"


@pytest.fixture
def engine(tmp_path: Path) -> WikiQueryEngine:
    structure = WikiStructure(tmp_path)
    structure.ensure_structure()
    llm = AsyncMock()
    llm.ainvoke.return_value = AIMessage(content="answer")
    return WikiQueryEngine(llm=llm, structure=structure, config=WikiConfig())


async def _publish(engine: WikiQueryEngine, name: str, text: str) -> None:
    content = _BODY.format(text=text)
    engine._structure.get_concept_file_path(name).write_text(content, encoding="utf-8")
    await engine._indexer.upsert(name, content)


@pytest.mark.parametrize(
    ("dir_path", "prefix"),
    [("notes", "notes/"), ("/notes/", "notes/"), ("a/b", "a/b/"), ("", ""), ("/", "")],
)
def test_a_directory_prefix_ends_in_a_slash_and_the_vault_root_has_none(dir_path: str, prefix: str) -> None:
    assert _directory_prefix(dir_path) == prefix


def test_a_page_lies_under_a_prefix_by_its_name_and_anywhere_without_prefixes() -> None:
    assert _under("notes/zebra", ("notes/",))
    assert _under("notes/zebra", ("other/", "notes/"))
    assert not _under("other/zebra", ("notes/",))
    assert _under("other/zebra", ())


@pytest.mark.asyncio
async def test_sidecar_seeds_are_the_candidates_under_the_matching_directories(engine: WikiQueryEngine) -> None:
    await engine._indexer.upsert_sidecar("notes", level=0, content="zebra migration summary")
    config = WikiQueryConfig()

    names = await engine._sidecar_seed_names(
        "zebra", ["notes/herd", "other/herd", "notes/herd", "notes/water"], scope=(), top_n=5, query_config=config
    )

    assert names == ["notes/herd", "notes/water"]


@pytest.mark.asyncio
async def test_a_sidecar_for_the_vault_root_keeps_every_candidate_inside_the_scope(engine: WikiQueryEngine) -> None:
    await engine._indexer.upsert_sidecar("", level=0, content="zebra overview")

    names = await engine._sidecar_seed_names(
        "zebra", ["notes/herd", "other/herd"], scope=("notes/",), top_n=5, query_config=WikiQueryConfig()
    )

    assert names == ["notes/herd"]


@pytest.mark.asyncio
async def test_no_matching_sidecar_gives_no_seeds(engine: WikiQueryEngine) -> None:
    await engine._indexer.upsert_sidecar("notes", level=0, content="giraffe diet")

    names = await engine._sidecar_seed_names("zebra", ["notes/herd"], scope=(), top_n=5, query_config=WikiQueryConfig())

    assert names == []


@pytest.mark.asyncio
async def test_a_failing_sidecar_search_gives_no_seeds(
    engine: WikiQueryEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(engine._indexer, "search_sidecars", AsyncMock(side_effect=RuntimeError("index busy")))

    names = await engine._sidecar_seed_names("zebra", ["notes/herd"], scope=(), top_n=5, query_config=WikiQueryConfig())

    assert names == []


@pytest.mark.asyncio
async def test_a_failing_page_index_search_leaves_the_question_without_pages(
    engine: WikiQueryEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _publish(engine, "zebra-herd", "Zebras migrate in herds.")
    monkeypatch.setattr(engine._indexer, "search", AsyncMock(side_effect=RuntimeError("index busy")))

    result = await engine.query("zebra")

    assert result.related_articles == []


@pytest.mark.asyncio
async def test_raw_claim_mode_falls_back_to_auto_when_no_page_states_a_matching_claim(engine: WikiQueryEngine) -> None:
    await _publish(engine, "zebra-herd", "Zebras migrate in herds.")

    result = await engine.query("zebra", query_config=WikiQueryConfig(query_mode="raw_claim"))

    assert [Path(article).stem for article in result.related_articles] == ["zebra-herd"]
