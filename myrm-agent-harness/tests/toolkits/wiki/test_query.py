from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from langchain_core.messages import AIMessage

from myrm_agent_harness.toolkits.wiki.core.config import WikiConfig, WikiQueryConfig
from myrm_agent_harness.toolkits.wiki.core.structure import WikiStructure
from myrm_agent_harness.toolkits.wiki.retrieval.query import WikiQueryEngine


@pytest.fixture
def wiki_structure(tmp_path: Path) -> WikiStructure:
    structure = WikiStructure(tmp_path)
    structure.ensure_structure()
    return structure


@pytest.fixture
def mock_llm() -> AsyncMock:
    llm = AsyncMock()
    llm.ainvoke.return_value = AIMessage(content="This is the answer from the wiki.")
    return llm


@pytest.mark.asyncio
async def test_wiki_query_engine_fts5(wiki_structure: WikiStructure, mock_llm: AsyncMock) -> None:
    config = WikiConfig(enable_semantic_search=True)
    engine = WikiQueryEngine(llm=mock_llm, structure=wiki_structure, config=config)

    # Upsert to FTS5
    article_path = wiki_structure.get_concept_file_path("Test Concept")
    article_path.write_text("## Compiled Truth\nHere is a test about gravity.", encoding="utf-8")
    await engine._indexer.upsert("Test Concept", "## Compiled Truth\nHere is a test about gravity.")

    result = await engine.query("What is gravity?")
    assert result.question == "What is gravity?"
    assert "Here is a test about gravity" in result.answer
    assert len(result.related_articles) == 1
    assert "test-concept.md" in str(result.related_articles[0])


@pytest.mark.asyncio
async def test_wiki_query_engine_uses_directory_sidecars(wiki_structure: WikiStructure, mock_llm: AsyncMock) -> None:
    config = WikiConfig(enable_semantic_search=True)
    engine = WikiQueryEngine(llm=mock_llm, structure=wiki_structure, config=config)

    article_path = wiki_structure.get_concept_file_path("ProjectA/API")
    article_path.write_text("## Compiled Truth\nAPI supports key rotation.", encoding="utf-8")

    await engine._indexer.upsert("ProjectA/API", "## Compiled Truth\nAPI supports key rotation.")
    await engine._indexer.upsert_sidecar(
        "projecta",
        level=0,
        content="ProjectA service abstraction summary.",
    )
    await engine._indexer.upsert_sidecar(
        "projecta",
        level=1,
        content="ProjectA API and deployment overview.",
    )

    result = await engine.query("How does projecta api work?")
    assert "Directory projecta (L0)" in result.answer
    assert "Directory projecta (L1)" in result.answer
    assert any("projecta/api.md" in article.lower() for article in result.related_articles)
    assert any(s.level == "L0" and s.article_path.endswith("/.abstract.md") for s in result.source_snippets)
    assert any(s.level == "L1" and s.article_path.endswith("/.overview.md") for s in result.source_snippets)
    assert any(s.level == "L2" for s in result.source_snippets)


@pytest.mark.asyncio
async def test_wiki_query_engine_respects_zero_sidecar_directory_budget(
    wiki_structure: WikiStructure, mock_llm: AsyncMock
) -> None:
    config = WikiConfig(enable_semantic_search=True)
    query_config = WikiQueryConfig(max_sidecar_directories=0)
    engine = WikiQueryEngine(
        llm=mock_llm,
        structure=wiki_structure,
        config=config,
        query_config=query_config,
    )

    article_path = wiki_structure.get_concept_file_path("ProjectB/Guide")
    article_path.write_text("## Compiled Truth\nGuide content.", encoding="utf-8")
    await engine._indexer.upsert("ProjectB/Guide", "## Compiled Truth\nGuide content.")
    await engine._indexer.upsert_sidecar("projectb", level=0, content="ProjectB summary.")

    result = await engine.query("ProjectB")
    assert "Directory projectb (L0)" not in result.answer
    assert any("projectb/guide.md" in article.lower() for article in result.related_articles)
    assert all(s.level != "L0" for s in result.source_snippets)


@pytest.mark.asyncio
async def test_wiki_query_hot_only_when_no_matches(wiki_structure: WikiStructure, mock_llm: AsyncMock) -> None:
    config = WikiConfig(enable_semantic_search=True)
    engine = WikiQueryEngine(llm=mock_llm, structure=wiki_structure, config=config)

    from myrm_agent_harness.toolkits.wiki.pipeline.cognitive_map import (
        WikiCognitiveMapService,
        WikiMapEvent,
        WikiMapEventType,
    )

    WikiCognitiveMapService(wiki_structure).refresh(
        WikiMapEvent(event_type=WikiMapEventType.COMPILE, summary="Test refresh for hot-only query"),
    )

    result = await engine.query("Unknown concept with no wiki hits")
    assert result.confidence_score == 0.1
    assert "No matching wiki articles were found" in result.answer
    assert "Recent vault context" in result.answer
    assert "Recent activity log" in result.answer
    assert "Test refresh for hot-only query" in result.answer
    assert result.related_articles == []


@pytest.mark.asyncio
async def test_wiki_query_engine_no_results(wiki_structure: WikiStructure, mock_llm: AsyncMock) -> None:
    config = WikiConfig(enable_semantic_search=True)
    engine = WikiQueryEngine(llm=mock_llm, structure=wiki_structure, config=config)

    result = await engine.query("Unknown concept")
    assert result.answer == "No relevant information found in wiki. Consider ingesting more documents."
    assert len(result.related_articles) == 0


@pytest.mark.asyncio
async def test_load_articles_context_extraction(wiki_structure: WikiStructure, mock_llm: AsyncMock) -> None:
    """_load_articles_context extracts YAML frontmatter + Compiled Truth section and citation snippets."""
    config = WikiConfig(enable_semantic_search=False)
    engine = WikiQueryEngine(llm=mock_llm, structure=wiki_structure, config=config)

    p = wiki_structure.get_concept_file_path("TestArticle")
    p.write_text(
        "---\ntitle: Test\nsources: [a.md]\n---\n\n## Compiled Truth\nThe real content.\n\n## Raw Notes\nShould be excluded.",
        encoding="utf-8",
    )

    context, snippets = await engine._load_articles_context([p], [])
    assert "The real content" in context
    assert "Raw Notes" not in context
    assert "sources:" in context
    assert len(snippets) == 1
    assert snippets[0].snippet == "The real content."
    assert snippets[0].section == "Compiled Truth"
    assert snippets[0].article_name == "testarticle"


@pytest.mark.asyncio
async def test_load_articles_context_emits_sidecar_snippets(wiki_structure: WikiStructure, mock_llm: AsyncMock) -> None:
    config = WikiConfig(enable_semantic_search=True)
    engine = WikiQueryEngine(llm=mock_llm, structure=wiki_structure, config=config)

    p = wiki_structure.get_concept_file_path("TeamA/Runbook")
    p.write_text("## Compiled Truth\nRunbook details.", encoding="utf-8")
    await engine._indexer.upsert("TeamA/Runbook", "## Compiled Truth\nRunbook details.")
    await engine._indexer.upsert_sidecar("teama", level=0, content="TeamA abstract summary.")
    await engine._indexer.upsert_sidecar("teama", level=1, content="TeamA overview notes.")

    _context, snippets = await engine._load_articles_context([p], [])
    levels = {snippet.level for snippet in snippets}
    assert {"L0", "L1", "L2"} <= levels
    assert any(snippet.article_path == "teama/.abstract.md" for snippet in snippets)
    assert any(snippet.article_path == "teama/.overview.md" for snippet in snippets)


class TestExtractSnippet:
    """Unit tests for WikiQueryEngine._extract_snippet static method."""

    def test_basic_paragraph(self) -> None:
        content = "## Compiled Truth\nFirst paragraph here."
        snippet, section = WikiQueryEngine._extract_snippet(content)
        assert snippet == "First paragraph here."
        assert section == "Compiled Truth"

    def test_empty_content(self) -> None:
        snippet, section = WikiQueryEngine._extract_snippet("")
        assert snippet == ""
        assert section == ""

    def test_only_headings(self) -> None:
        content = "## Section A\n## Section B\n"
        snippet, section = WikiQueryEngine._extract_snippet(content)
        assert snippet == ""
        assert section == "Section A"

    def test_yaml_frontmatter_stripped(self) -> None:
        content = "---\ntitle: Test\n---\n\n## Summary\nActual content."
        snippet, section = WikiQueryEngine._extract_snippet(content)
        assert "title:" not in snippet
        assert snippet == "Actual content."
        assert section == "Summary"

    def test_truncation_at_max_chars(self) -> None:
        long_text = "## Info\n" + "A" * 600
        snippet, section = WikiQueryEngine._extract_snippet(long_text, max_chars=500)
        assert snippet.endswith("…")
        raw_part = snippet[:-1]
        assert len(raw_part) <= 500
        assert section == "Info"

    def test_stops_at_first_paragraph_break(self) -> None:
        content = "## Topic\nFirst line.\n\nSecond paragraph."
        snippet, section = WikiQueryEngine._extract_snippet(content)
        assert snippet == "First line."
        assert section == "Topic"

    @pytest.mark.asyncio
    async def test_query_populates_source_snippets(self, wiki_structure: WikiStructure, mock_llm: AsyncMock) -> None:
        config = WikiConfig(enable_semantic_search=False)
        engine = WikiQueryEngine(llm=mock_llm, structure=wiki_structure, config=config)

        p = wiki_structure.get_concept_file_path("Revenue")
        body = "## Compiled Truth\nRevenue grew by 15.3% year over year."
        p.write_text(body, encoding="utf-8")
        await engine._indexer.upsert("Revenue", body)

        result = await engine.query("What is revenue growth?")
        assert len(result.source_snippets) == 1
        assert "15.3%" in result.source_snippets[0].snippet
        assert result.source_snippets[0].section == "Compiled Truth"


@pytest.mark.asyncio
async def test_load_articles_context_no_compiled_truth(wiki_structure: WikiStructure, mock_llm: AsyncMock) -> None:
    """When article has no Compiled Truth section, full content is used as fallback."""
    config = WikiConfig(enable_semantic_search=False)
    engine = WikiQueryEngine(llm=mock_llm, structure=wiki_structure, config=config)

    p = wiki_structure.get_concept_file_path("PlainArticle")
    p.write_text("Just plain text without any section headers.", encoding="utf-8")

    context, snippets = await engine._load_articles_context([p], [])
    assert "plain text" in context
    assert len(snippets) == 1
    assert "plain text" in snippets[0].snippet


@pytest.mark.asyncio
async def test_load_articles_context_missing_file(wiki_structure: WikiStructure, mock_llm: AsyncMock) -> None:
    """_load_articles_context gracefully handles missing files."""
    config = WikiConfig(enable_semantic_search=False)
    engine = WikiQueryEngine(llm=mock_llm, structure=wiki_structure, config=config)

    missing = wiki_structure.get_concept_file_path("NonExistent")
    context, snippets = await engine._load_articles_context([missing], [])
    assert context == ""
    assert snippets == []


@pytest.mark.asyncio
async def test_load_articles_context_claim_snapshot_status_stale(
    wiki_structure: WikiStructure, mock_llm: AsyncMock
) -> None:
    """Claim evidence snippets should expose stale snapshot when raw source changes."""
    import hashlib

    config = WikiConfig(enable_semantic_search=False)
    engine = WikiQueryEngine(llm=mock_llm, structure=wiki_structure, config=config)

    raw_file = wiki_structure.raw_dir / "source.md"
    raw_bytes = b"original body"
    raw_file.write_bytes(raw_bytes)
    pinned = hashlib.sha256(raw_bytes).hexdigest()

    concept_path = wiki_structure.get_concept_file_path("Budget")
    concept_path.write_text(
        f"""---
type: concept
claims:
  - id: claim.budget
    text: Budget fact
    status: supported
    evidence:
      - kind: raw-note
        path: raw/source.md
        contentSha256: {pinned}
---
## Compiled Truth
Budget fact
""",
        encoding="utf-8",
    )
    raw_file.write_bytes(b"modified body")

    _context, snippets = await engine._load_articles_context([concept_path], [])
    claim_snippets = [snippet for snippet in snippets if snippet.section == "Claim"]
    assert len(claim_snippets) == 1
    assert claim_snippets[0].evidence_snapshot_status == "stale"
    assert claim_snippets[0].evidence_path == "raw/source.md"


@pytest.mark.asyncio
async def test_wiki_query_engine_index_first_routing(wiki_structure: WikiStructure, mock_llm: AsyncMock) -> None:
    """Index catalog seeds retrieval before the page index when rows match the query."""
    config = WikiConfig(enable_semantic_search=False)
    engine = WikiQueryEngine(llm=mock_llm, structure=wiki_structure, config=config)

    ml_path = wiki_structure.get_concept_file_path("MachineLearning/Transformers")
    ml_path.write_text("## Compiled Truth\nTransformers use self-attention.", encoding="utf-8")

    cooking_path = wiki_structure.get_concept_file_path("Cooking/Pasta")
    cooking_path.write_text(
        "## Compiled Truth\nPasta cooking techniques and kitchen attention to detail.",
        encoding="utf-8",
    )

    index_path = wiki_structure.get_index_file_path()
    index_path.parent.mkdir(parents=True, exist_ok=True)
    index_path.write_text(
        """# Wiki Index

## concept

- [[MachineLearning/Transformers]] — Neural network architecture using self-attention
- [[Cooking/Pasta]] — Italian noodle dishes
""",
        encoding="utf-8",
    )

    result = await engine.query("transformers architecture attention")
    assert any("machinelearning/transformers" in article.lower() for article in result.related_articles)
    assert "Index routing (L0)" in result.answer
    index_snippets = [snippet for snippet in result.source_snippets if snippet.section == "index_routing"]
    assert len(index_snippets) == 1
    assert index_snippets[0].level == "L0"
    assert index_snippets[0].article_path == "wiki/index.md"


@pytest.mark.asyncio
async def test_wiki_query_engine_index_first_with_sidecar_scope(
    wiki_structure: WikiStructure, mock_llm: AsyncMock
) -> None:
    """Index seeds scope sidecar routing instead of short-circuiting it."""
    config = WikiConfig(enable_semantic_search=True)
    engine = WikiQueryEngine(llm=mock_llm, structure=wiki_structure, config=config)

    article_path = wiki_structure.get_concept_file_path("ProjectA/API")
    article_path.write_text("## Compiled Truth\nAPI supports key rotation.", encoding="utf-8")
    await engine._indexer.upsert("ProjectA/API", "## Compiled Truth\nAPI supports key rotation.")
    await engine._indexer.upsert_sidecar("projecta", level=0, content="ProjectA service abstraction summary.")

    index_path = wiki_structure.get_index_file_path()
    index_path.write_text(
        """# Wiki Index

## concept

- [[ProjectA/API]] — ProjectA API key rotation policy
""",
        encoding="utf-8",
    )

    result = await engine.query("How does projecta api rotation work?")
    assert "Directory projecta (L0)" in result.answer
    assert any("projecta/api.md" in article.lower() for article in result.related_articles)
    assert any(snippet.section == "index_routing" for snippet in result.source_snippets)


@pytest.mark.asyncio
async def test_wiki_query_engine_index_routing_confines_the_answer_to_the_routed_directory(
    wiki_structure: WikiStructure, mock_llm: AsyncMock
) -> None:
    engine = WikiQueryEngine(llm=mock_llm, structure=wiki_structure, config=WikiConfig())
    routed = "## Compiled Truth\nAPI key rotation for the billing service."
    elsewhere = "## Compiled Truth\nAPI key rotation rotation rotation, the full rotation guide."
    wiki_structure.get_concept_file_path("ProjectA/API").write_text(routed, encoding="utf-8")
    wiki_structure.get_concept_file_path("Other/Rotation").write_text(elsewhere, encoding="utf-8")
    await engine._indexer.upsert("ProjectA/API", routed)
    await engine._indexer.upsert("Other/Rotation", elsewhere)
    wiki_structure.get_index_file_path().write_text(
        "# Wiki Index\n\n## concept\n\n- [[projecta/api]] — ProjectA API key rotation policy\n",
        encoding="utf-8",
    )
    question = "api key rotation guide"

    routed_only = await engine.query(question)
    unrouted = await engine.query(question, query_config=WikiQueryConfig(index_first_enabled=False))

    assert [Path(article).stem for article in routed_only.related_articles] == ["api"]
    assert {Path(article).stem for article in unrouted.related_articles} == {"api", "rotation"}


@pytest.mark.asyncio
async def test_wiki_query_engine_index_first_disabled_falls_back_to_the_page_index(
    wiki_structure: WikiStructure, mock_llm: AsyncMock
) -> None:
    config = WikiConfig(enable_semantic_search=False)
    query_config = WikiQueryConfig(index_first_enabled=False)
    engine = WikiQueryEngine(
        llm=mock_llm,
        structure=wiki_structure,
        config=config,
        query_config=query_config,
    )

    concept_path = wiki_structure.get_concept_file_path("OnlyKeyword")
    body = "## Compiled Truth\nOnly keyword concept body."
    concept_path.write_text(body, encoding="utf-8")
    await engine._indexer.upsert("OnlyKeyword", body)

    index_path = wiki_structure.get_index_file_path()
    index_path.write_text(
        "- [[Other/Concept]] — Unrelated index row summary\n",
        encoding="utf-8",
    )

    result = await engine.query("Only keyword concept body")
    assert any("onlykeyword" in article.lower() for article in result.related_articles)
    assert "Index routing (L0)" not in result.answer


@pytest.mark.asyncio
async def test_best_first_query_expands_graph_within_budget(wiki_structure: WikiStructure, mock_llm: AsyncMock) -> None:
    """Only the page the question names is indexed: the heavier of its two neighbors comes in through the graph."""
    config = WikiConfig(enable_semantic_search=False)
    query_config = WikiQueryConfig(max_context_articles=2, best_first_max_expansions=12)
    engine = WikiQueryEngine(
        llm=mock_llm,
        structure=wiki_structure,
        config=config,
        query_config=query_config,
    )

    for name in ("BetaNode", "GammaNode"):
        path = wiki_structure.get_concept_file_path(name)
        path.write_text(f"## Compiled Truth\n{name} shared expansion keyword.", encoding="utf-8")
    alpha = "## Compiled Truth\nAlphaNode shared expansion keyword, see [[BetaNode]] and [[GammaNode]]."
    wiki_structure.get_concept_file_path("AlphaNode").write_text(alpha, encoding="utf-8")
    await engine._indexer.upsert("AlphaNode", alpha)

    with engine._indexer._get_conn() as conn:
        conn.execute(
            "UPDATE wiki_edges SET weight = ? WHERE source = ? AND target = ?",
            (10.0, "alphanode", "betanode"),
        )
        conn.execute(
            "UPDATE wiki_edges SET weight = ? WHERE source = ? AND target = ?",
            (1.0, "alphanode", "gammanode"),
        )

    result = await engine.query("AlphaNode shared expansion keyword")
    lowered = [article.lower() for article in result.related_articles]
    assert any("alphanode" in article for article in lowered)
    assert any("betanode" in article for article in lowered)
    assert not any("gammanode" in article for article in lowered)


def test_read_log_context_returns_empty_when_missing(wiki_structure: WikiStructure) -> None:
    from myrm_agent_harness.toolkits.wiki.pipeline.cognitive_map.writer import read_log_context

    assert read_log_context(wiki_structure) == ""


def test_read_log_context_truncates_large_log(wiki_structure: WikiStructure) -> None:
    from myrm_agent_harness.toolkits.wiki.pipeline.cognitive_map.writer import read_log_context

    log_path = wiki_structure.get_log_file_path()
    log_path.write_text("# Wiki activity log\n\n" + "x" * 3_000, encoding="utf-8")
    context = read_log_context(wiki_structure, max_chars=100)
    assert context.endswith("[truncated]")
    assert len(context) < 200


@pytest.mark.asyncio
async def test_wiki_query_includes_recent_activity_log(wiki_structure: WikiStructure, mock_llm: AsyncMock) -> None:
    from myrm_agent_harness.toolkits.wiki.pipeline.cognitive_map.events import WikiMapEvent, WikiMapEventType
    from myrm_agent_harness.toolkits.wiki.pipeline.cognitive_map.writer import append_log_entry

    append_log_entry(
        wiki_structure,
        WikiMapEvent(
            event_type=WikiMapEventType.COMPILE,
            summary="Compiled arxiv transformer survey",
        ),
    )

    config = WikiConfig(enable_semantic_search=False)
    engine = WikiQueryEngine(llm=mock_llm, structure=wiki_structure, config=config)
    concept_path = wiki_structure.get_concept_file_path("Transformer")
    body = "## Compiled Truth\nAttention is all you need."
    concept_path.write_text(body, encoding="utf-8")
    await engine._indexer.upsert("Transformer", body)

    result = await engine.query("What is transformer?")
    assert result.related_articles
    assert "Recent activity log" in result.answer
    assert "Compiled arxiv transformer survey" in result.answer
