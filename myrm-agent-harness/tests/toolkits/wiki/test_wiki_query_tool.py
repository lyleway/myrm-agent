"""Tests for the wiki_query tool: answers, refusal, citations, source metadata and unread-page notes."""

import re
from unittest.mock import AsyncMock, MagicMock

import pytest
from langchain_core.messages import AIMessage
from langchain_core.tools import BaseTool

from myrm_agent_harness.toolkits.wiki import (
    WikiCompiler,
    WikiConfig,
    WikiQueryEngine,
    WikiStructure,
    create_wiki_tools,
)
from myrm_agent_harness.toolkits.wiki.retrieval.indexer import WikiIndexer

# (tools, mocked compiler, mocked query engine)
DirectMockTools = tuple[list[BaseTool], MagicMock, MagicMock]


async def _write_indexed_page(structure: WikiStructure, name: str, content: str) -> None:
    """A page on disk and in the page index, the state the compile pipeline leaves it in."""
    (structure.concepts_dir / f"{name}.md").write_text(content)
    await WikiIndexer(structure, WikiConfig()).upsert(name, content)


@pytest.mark.asyncio
async def test_wiki_query_tool(
    wiki_tools: list[BaseTool],
    wiki_structure: WikiStructure,
    mock_llm: MagicMock,
) -> None:
    """Test wiki_query tool."""
    query_tool = next(tool for tool in wiki_tools if tool.name == "wiki_query_tool")

    await _write_indexed_page(wiki_structure, "test-concept", "# Test Concept\n\nTest content")

    mock_llm.ainvoke.return_value = AIMessage(content="This is the answer to the question.")

    result = await query_tool.ainvoke({"question": "What is Test Concept?"})

    assert isinstance(result, dict)
    assert "<<<UNTRUSTED_DATA" in result["content"]
    assert "Test Concept" in result["content"]
    assert "metadata" in result
    assert result["metadata"]["sources"][0]["filename"] == "test-concept"


@pytest.mark.asyncio
async def test_wiki_query_with_related_articles(
    wiki_tools: list[BaseTool],
    wiki_structure: WikiStructure,
    mock_llm: MagicMock,
) -> None:
    """Test wiki_query returns related articles and archive status."""
    query_tool = next(tool for tool in wiki_tools if tool.name == "wiki_query_tool")

    await _write_indexed_page(wiki_structure, "concept-a", "# Concept A\nContent A")
    await _write_indexed_page(wiki_structure, "concept-b", "# Concept B\nContent B")

    mock_llm.ainvoke.return_value = AIMessage(content="Detailed answer about concepts.")

    result = await query_tool.ainvoke({"question": "Tell me about Concept A and B"})

    assert isinstance(result, dict)
    assert "<<<UNTRUSTED_DATA" in result["content"]
    assert "metadata" in result
    assert len(result["metadata"]["sources"]) == 2


@pytest.mark.asyncio
async def test_wiki_query_no_articles(
    wiki_tools: list[BaseTool],
    mock_llm: MagicMock,
) -> None:
    """Test wiki_query hard refusal when no articles exist (no hallucination path)."""
    query_tool = next(tool for tool in wiki_tools if tool.name == "wiki_query_tool")

    result = await query_tool.ainvoke({"question": "What is this?"})

    assert "REFUSED" in result
    assert "no verified basis" in result


async def _index_zebra_pages(structure: WikiStructure, count: int) -> None:
    for index in range(count):
        await _write_indexed_page(
            structure, f"zebra-herd-{index}", f"# Zebra Herd {index}\n\nZebras migrate in herd {index}."
        )


@pytest.mark.asyncio
async def test_wiki_query_tells_the_model_which_retrieved_pages_it_did_not_read(
    wiki_tools: list[BaseTool],
    wiki_structure: WikiStructure,
) -> None:
    """The model reads `content`, so a retrieved page left out of the context is named there, not only in the logs."""
    query_tool = next(tool for tool in wiki_tools if tool.name == "wiki_query_tool")
    await _index_zebra_pages(wiki_structure, 5)

    result = await query_tool.ainvoke({"question": "zebra herds"})

    heading = "## Retrieved pages not read\nRead 3 of 5 retrieved pages. Not read: "
    assert heading in result["content"]
    unread = set(re.findall(r"\[\[(zebra-herd-\d)\]\]", result["content"].split(heading, 1)[1]))
    read = {source["filename"] for source in result["metadata"]["sources"]}
    assert len(unread) == 2
    assert len(read) == 3
    assert unread.isdisjoint(read)


@pytest.mark.asyncio
async def test_wiki_query_adds_no_unread_note_when_every_retrieved_page_was_read(
    wiki_tools: list[BaseTool],
    wiki_structure: WikiStructure,
) -> None:
    query_tool = next(tool for tool in wiki_tools if tool.name == "wiki_query_tool")
    await _index_zebra_pages(wiki_structure, 2)

    result = await query_tool.ainvoke({"question": "zebra herds"})

    assert len(result["metadata"]["sources"]) == 2
    assert "Retrieved pages not read" not in result["content"]


@pytest.mark.asyncio
async def test_wiki_query_files_back_only_the_text_it_read_from_pages(
    wiki_tools: list[BaseTool],
    wiki_structure: WikiStructure,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A filed-back answer becomes source material of the next compile, so the unread-pages note stays out of it."""
    # How a query's confidence is scored is not under test; the answer only has to be archive-grade.
    monkeypatch.setattr(WikiQueryEngine, "_derive_query_confidence", staticmethod(lambda **_kwargs: 0.9))
    query_tool = next(tool for tool in wiki_tools if tool.name == "wiki_query_tool")
    await _index_zebra_pages(wiki_structure, 5)

    result = await query_tool.ainvoke({"question": "zebra herds"})

    (archive,) = wiki_structure.raw_dir.glob("query_archive_*.md")
    archived = archive.read_text(encoding="utf-8")
    assert "Retrieved pages not read" in result["content"]
    assert "Zebras migrate in herd 0." in archived
    assert "Retrieved pages not read" not in archived


@pytest.fixture
def direct_mock_tools(wiki_structure: WikiStructure) -> DirectMockTools:
    """Create tools with directly mocked compiler/query for error path testing."""
    mock_compiler = MagicMock(spec=WikiCompiler)
    mock_query_engine = MagicMock(spec=WikiQueryEngine)

    tools = create_wiki_tools(mock_compiler, mock_query_engine, wiki_structure)
    return tools, mock_compiler, mock_query_engine


@pytest.mark.asyncio
async def test_wiki_query_exception_at_tools_layer(direct_mock_tools: DirectMockTools) -> None:
    """Test wiki_query error path when query_engine.query raises."""
    tools, _, mock_qe = direct_mock_tools
    query_tool = next(t for t in tools if t.name == "wiki_query_tool")

    mock_qe.query = AsyncMock(side_effect=RuntimeError("query crash"))

    result = await query_tool.ainvoke({"question": "test?"})

    assert "failed" in result.lower()


@pytest.mark.asyncio
async def test_wiki_query_with_should_archive(direct_mock_tools: DirectMockTools) -> None:
    """Test wiki_query when result has should_archive=True."""
    from myrm_agent_harness.toolkits.wiki.core.types import QueryResult

    tools, _, mock_qe = direct_mock_tools
    query_tool = next(t for t in tools if t.name == "wiki_query_tool")

    mock_qe.query = AsyncMock(
        return_value=QueryResult(
            question="test",
            answer="Great answer",
            related_articles=["concept-a", "concept-b"],
            should_archive=True,
        )
    )

    result = await query_tool.ainvoke({"question": "test"})

    assert isinstance(result, dict)
    assert "metadata" in result
    assert result["metadata"]["sources"][0]["filename"] == "concept-a"
    assert result["metadata"]["sources"][1]["filename"] == "concept-b"


@pytest.mark.asyncio
async def test_wiki_query_includes_sidecar_sources(direct_mock_tools: DirectMockTools) -> None:
    """wiki_query emits directory sidecar citations alongside article citations."""
    from myrm_agent_harness.toolkits.wiki.core.types import QueryResult, SourceSnippet

    tools, _, mock_qe = direct_mock_tools
    query_tool = next(t for t in tools if t.name == "wiki_query_tool")

    mock_qe.query = AsyncMock(
        return_value=QueryResult(
            question="test",
            answer="Layered wiki answer",
            related_articles=["/tmp/wiki/concept-a.md"],
            confidence_score=0.9,
            source_snippets=[
                SourceSnippet(
                    article_path="domain/.abstract.md",
                    article_name="domain",
                    snippet="Domain summary",
                    section="Directory Abstract",
                    level="L0",
                ),
                SourceSnippet(
                    article_path="/tmp/wiki/concept-a.md",
                    article_name="concept-a",
                    snippet="Concept details",
                    section="Compiled Truth",
                    level="L2",
                ),
            ],
        )
    )

    result = await query_tool.ainvoke({"question": "test"})
    sources = result["metadata"]["sources"]
    assert len(sources) == 2
    assert sources[0]["level"] == "L0"
    assert sources[0]["path"] == "domain/.abstract.md"
    assert sources[1]["level"] == "L2"
    assert sources[1]["path"] == "/tmp/wiki/concept-a.md"


@pytest.mark.asyncio
async def test_wiki_query_asset_only_returns_sources(direct_mock_tools: DirectMockTools) -> None:
    """Asset-only wiki hits must not early-exit when related_articles is empty."""
    from myrm_agent_harness.toolkits.wiki.core.types import QueryResult, SourceSnippet

    tools, _, mock_qe = direct_mock_tools
    query_tool = next(t for t in tools if t.name == "wiki_query_tool")

    mock_qe.query = AsyncMock(
        return_value=QueryResult(
            question="architecture diagram",
            answer="The diagram shows three tiers.",
            related_articles=[],
            confidence_score=0.5,
            source_snippets=[
                SourceSnippet(
                    article_path="wiki/assets/arch.png",
                    article_name="architecture",
                    snippet="Three-tier system diagram",
                    section="Image",
                    level="L2",
                    hit_kind="asset",
                    asset_filename="arch.png",
                )
            ],
        )
    )

    result = await query_tool.ainvoke({"question": "architecture diagram"})
    assert isinstance(result, dict)
    sources = result["metadata"]["sources"]
    assert len(sources) == 1
    assert sources[0]["hit_kind"] == "asset"
    assert "UNTRUSTED_DATA" in result["content"]


@pytest.mark.asyncio
async def test_wiki_query_injects_wiki_scope_id(wiki_structure: WikiStructure) -> None:
    from myrm_agent_harness.toolkits.wiki.core.types import QueryResult, SourceSnippet

    mock_compiler = MagicMock(spec=WikiCompiler)
    mock_query_engine = MagicMock(spec=WikiQueryEngine)
    tools = create_wiki_tools(
        mock_compiler,
        mock_query_engine,
        wiki_structure,
        wiki_scope_id="agent-scope-42",
    )
    query_tool = next(t for t in tools if t.name == "wiki_query_tool")
    mock_query_engine.query = AsyncMock(
        return_value=QueryResult(
            question="screenshot",
            answer="Image caption match",
            related_articles=["wiki/assets/sha_ui.png"],
            confidence_score=0.77,
            source_snippets=[
                SourceSnippet(
                    article_path="wiki/assets/sha_ui.png",
                    article_name="ui",
                    snippet="Login screen mockup",
                    section="Image",
                    level="L2",
                    hit_kind="asset",
                    asset_filename="sha_ui.png",
                )
            ],
        )
    )

    result = await query_tool.ainvoke({"question": "screenshot"})
    assert result["metadata"]["sources"][0]["agent_id"] == "agent-scope-42"


@pytest.mark.asyncio
async def test_wiki_query_emits_asset_source_metadata(direct_mock_tools: DirectMockTools) -> None:
    """wiki_query forwards asset hit metadata for chat thumbnails."""
    from myrm_agent_harness.toolkits.wiki.core.types import QueryResult, SourceSnippet

    tools, _, mock_qe = direct_mock_tools
    query_tool = next(t for t in tools if t.name == "wiki_query_tool")

    mock_qe.query = AsyncMock(
        return_value=QueryResult(
            question="screenshot",
            answer="Image caption match",
            related_articles=["wiki/assets/sha_ui.png"],
            confidence_score=0.77,
            source_snippets=[
                SourceSnippet(
                    article_path="wiki/assets/sha_ui.png",
                    article_name="ui",
                    snippet="Login screen mockup",
                    section="Image",
                    level="L2",
                    hit_kind="asset",
                    asset_filename="sha_ui.png",
                )
            ],
        )
    )

    result = await query_tool.ainvoke({"question": "screenshot"})
    sources = result["metadata"]["sources"]
    assert len(sources) == 1
    assert sources[0]["hit_kind"] == "asset"
    assert sources[0]["asset_filename"] == "sha_ui.png"


@pytest.mark.asyncio
async def test_wiki_query_emits_claim_snapshot_status(direct_mock_tools: DirectMockTools) -> None:
    """wiki_query should forward claim evidence snapshot_status to chat metadata sources."""
    from myrm_agent_harness.toolkits.wiki.core.types import QueryResult, SourceSnippet

    tools, _, mock_qe = direct_mock_tools
    query_tool = next(t for t in tools if t.name == "wiki_query_tool")

    mock_qe.query = AsyncMock(
        return_value=QueryResult(
            question="Budget?",
            answer="Budget fact",
            related_articles=["/tmp/wiki/budget.md"],
            confidence_score=0.85,
            source_snippets=[
                SourceSnippet(
                    article_path="/tmp/wiki/budget.md",
                    article_name="budget",
                    snippet="Budget fact",
                    section="Claim",
                    level="L2",
                    claim_id="claim.budget",
                    claim_text="Budget fact",
                    evidence_path="raw/source.md",
                    line_range="1-3",
                    claim_status="supported",
                    evidence_content_sha256="abc123",
                    evidence_snapshot_status="stale",
                )
            ],
        )
    )

    result = await query_tool.ainvoke({"question": "Budget?"})
    sources = result["metadata"]["sources"]
    assert len(sources) == 1
    assert sources[0]["snapshot_status"] == "stale"
    assert sources[0]["claim_id"] == "claim.budget"
    assert sources[0]["claim_status"] == "supported"
    assert sources[0]["evidence_path"] == "raw/source.md"
    assert sources[0]["resource_uri"] == "raw/source.md@sha256:abc123"
    assert "claim.budget" in str(sources[0]["source_key"])
