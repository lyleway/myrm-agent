"""Wiki corpus source emission for memory_search_tool."""

from __future__ import annotations

import hashlib
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from myrm_agent_harness.toolkits.memory.agent_surface.memory_search_execution import search_wiki_corpus
from myrm_agent_harness.toolkits.memory.agent_surface.memory_search_policy import MemorySearchBackends
from myrm_agent_harness.toolkits.memory.agent_surface.tool_result_sources import (
    unpack_corpus_tool_result,
)
from myrm_agent_harness.toolkits.wiki.core.structure import WikiStructure
from myrm_agent_harness.toolkits.wiki.core.types import QueryResult, SourceSnippet, WikiQueryCoverage


@pytest.mark.asyncio
async def test_search_wiki_corpus_returns_metadata_sources_for_assets() -> None:
    result = QueryResult(
        question="diagram",
        answer="Found an architecture diagram.",
        related_articles=[],
        confidence_score=0.88,
        source_snippets=[
            SourceSnippet(
                article_path="wiki/assets/abc123_diagram.png",
                article_name="architecture",
                snippet="System overview diagram with three tiers.",
                section="Image",
                level="L2",
                hit_kind="asset",
                asset_filename="abc123_diagram.png",
            )
        ],
    )
    backends = MemorySearchBackends(
        query_wiki=AsyncMock(return_value=result),
        wiki_agent_id="agent-scope-1",
    )

    packed = await search_wiki_corpus(backends, "diagram")
    content, sources = unpack_corpus_tool_result(packed)

    assert "Found an architecture diagram." in content
    assert "UNTRUSTED_DATA" in content
    assert len(sources) == 1
    assert sources[0]["hit_kind"] == "asset"
    assert sources[0]["asset_filename"] == "abc123_diagram.png"
    assert sources[0]["type"] == "knowledge"
    assert sources[0]["agent_id"] == "agent-scope-1"
    assert "index" not in sources[0]


@pytest.mark.asyncio
async def test_search_wiki_corpus_wraps_answer_with_untrusted_tag() -> None:
    result = QueryResult(
        question="diagram",
        answer="Found an architecture diagram.",
        related_articles=[],
        confidence_score=0.88,
        source_snippets=[],
    )
    backends = MemorySearchBackends(query_wiki=AsyncMock(return_value=result))

    body = await search_wiki_corpus(backends, "diagram")
    content, _ = unpack_corpus_tool_result(body)

    assert isinstance(content, str)
    assert "UNTRUSTED_DATA" in content
    assert "Found an architecture diagram." in content


@pytest.mark.asyncio
async def test_search_wiki_corpus_empty_answer_fallback() -> None:
    result = QueryResult(
        question="missing",
        answer="   ",
        related_articles=[],
        confidence_score=0.0,
        source_snippets=[],
    )
    backends = MemorySearchBackends(query_wiki=AsyncMock(return_value=result))

    body = await search_wiki_corpus(backends, "missing")
    content, _ = unpack_corpus_tool_result(body)

    assert content == "No relevant wiki content found."


@pytest.mark.asyncio
async def test_search_wiki_corpus_tells_the_model_which_retrieved_pages_it_did_not_read() -> None:
    result = QueryResult(
        question="herds",
        answer="Zebras migrate in herds.",
        related_articles=[],
        coverage=WikiQueryCoverage(read=3, unread_pages=("giraffe-herd", "gnu-herd")),
    )
    backends = MemorySearchBackends(query_wiki=AsyncMock(return_value=result))

    content, _ = unpack_corpus_tool_result(await search_wiki_corpus(backends, "herds"))

    assert "Zebras migrate in herds.\n\n## Retrieved pages not read\nRead 3 of 5 retrieved pages." in content
    assert "Not read: [[giraffe-herd]], [[gnu-herd]]" in content
    assert content.index("Retrieved pages not read") < content.index("<<<END_UNTRUSTED_DATA")


@pytest.mark.asyncio
async def test_search_wiki_corpus_adds_no_unread_note_when_every_retrieved_page_was_read() -> None:
    result = QueryResult(
        question="herds",
        answer="Zebras migrate in herds.",
        related_articles=[],
        coverage=WikiQueryCoverage(read=2),
    )
    backends = MemorySearchBackends(query_wiki=AsyncMock(return_value=result))

    content, _ = unpack_corpus_tool_result(await search_wiki_corpus(backends, "herds"))

    assert "Zebras migrate in herds." in content
    assert "Retrieved pages not read" not in content


_PRICING_SNIPPET = SourceSnippet(
    article_path="/concepts/pricing.md",
    article_name="pricing",
    snippet="Plans cost 9 USD.",
)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "answer",
    [
        "No relevant information found in wiki. Consider ingesting more documents.",
        "## Retrieved articles for: refund policy\nPlans cost 9 USD.",
    ],
    ids=["nothing-retrieved", "context-below-the-floor"],
)
async def test_a_refused_result_is_no_content_and_cites_nothing(answer: str) -> None:
    """Context the engine refused for low confidence is no evidence: no quoted page, no source card, no LLM-Wiki tag."""
    result = QueryResult(
        question="refund policy",
        answer=answer,
        related_articles=["pricing"],
        confidence_score=0.2,
        refused=True,
        source_snippets=[_PRICING_SNIPPET],
    )
    backends = MemorySearchBackends(query_wiki=AsyncMock(return_value=result), wiki_agent_id="agent-scope-1")

    content, sources = unpack_corpus_tool_result(await search_wiki_corpus(backends, "refund policy"))

    assert content == "No relevant wiki content found."
    assert sources == []


@pytest.mark.asyncio
async def test_an_empty_answer_cites_nothing() -> None:
    """A source card under an answer that says nothing would be a citation of nothing."""
    result = QueryResult(
        question="refund policy",
        answer="  ",
        related_articles=["pricing"],
        confidence_score=0.6,
        source_snippets=[_PRICING_SNIPPET],
    )
    backends = MemorySearchBackends(query_wiki=AsyncMock(return_value=result))

    content, sources = unpack_corpus_tool_result(await search_wiki_corpus(backends, "refund policy"))

    assert content == "No relevant wiki content found."
    assert sources == []


@pytest.mark.asyncio
async def test_search_wiki_corpus_metadata_includes_resource_uri_with_wiki_structure(tmp_path: Path) -> None:
    structure = WikiStructure(tmp_path)
    structure.ensure_structure()
    raw_file = structure.raw_dir / "notes.md"
    raw_bytes = b"Memory search wiki fallback"
    raw_file.write_bytes(raw_bytes)
    live_sha = hashlib.sha256(raw_bytes).hexdigest()

    result = QueryResult(
        question="notes",
        answer="Note from wiki corpus.",
        related_articles=[],
        confidence_score=0.7,
        source_snippets=[
            SourceSnippet(
                article_path="/concepts/notes.md",
                article_name="notes",
                snippet="Note from wiki corpus.",
                evidence_path="raw/notes.md",
                evidence_content_sha256="",
                evidence_snapshot_status="verified",
            )
        ],
    )
    backends = MemorySearchBackends(
        query_wiki=AsyncMock(return_value=result),
        wiki_structure=structure,
    )

    packed = await search_wiki_corpus(backends, "notes")
    _, sources = unpack_corpus_tool_result(packed)

    assert sources[0]["resource_uri"] == f"raw/notes.md@sha256:{live_sha}"
