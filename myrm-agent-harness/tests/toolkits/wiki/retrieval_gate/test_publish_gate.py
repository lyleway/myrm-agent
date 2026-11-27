"""A page that is not published is never cited, also when it matches more of the question's words than any published page."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from myrm_agent_harness.toolkits.wiki.core.config import WikiConfig
from myrm_agent_harness.toolkits.wiki.core.structure import WikiStructure
from myrm_agent_harness.toolkits.wiki.retrieval.indexer import WikiIndexer
from myrm_agent_harness.toolkits.wiki.retrieval.query import WikiQueryEngine

_MARKER = "UNPUBLISHED-MARKER"


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["draft", "blocked"])
async def test_a_page_that_is_not_published_is_not_cited_when_it_matches_more_words_than_the_published_one(
    tmp_path: Path, status: str
) -> None:
    structure = WikiStructure(tmp_path)
    structure.ensure_structure()
    config = WikiConfig()
    indexer = WikiIndexer(structure, config)
    pages = {
        "Published Graphs": ("published", "Graph traversal explained."),
        "Hidden Graphs": (status, f"{_MARKER} graph traversal algorithms."),
    }
    for name, (publish_status, body) in pages.items():
        content = f"---\npublish_status: {publish_status}\n---\n## Compiled Truth\n{body}\n"
        structure.get_concept_file_path(name).write_text(content, encoding="utf-8")
        await indexer.upsert(name, content)
    engine = WikiQueryEngine(llm=MagicMock(), structure=structure, config=config, indexer=indexer)

    result = await engine.query("graph traversal algorithms")

    assert [Path(article).stem for article in result.related_articles] == ["published-graphs"]
    assert _MARKER not in result.answer
    assert all(_MARKER not in snippet.snippet for snippet in result.source_snippets)
