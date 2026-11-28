"""Fixtures shared by the Wiki tests: the agent-tool fixtures (ingest, query, archive, path safety) and the reset of the process-wide FTS5 startup memo."""

from collections.abc import Iterator
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from langchain_core.tools import BaseTool

from myrm_agent_harness.toolkits.wiki import (
    WikiCompiler,
    WikiConfig,
    WikiQueryEngine,
    WikiStructure,
    create_wiki_tools,
)
from myrm_agent_harness.utils.db import fts5_health


@pytest.fixture(autouse=True)
def _forget_verified_fts5_indexes() -> Iterator[None]:
    """Make every wiki test open its index as the first open in a process.

    A passed FTS5 startup check is remembered by file identity for the life of the process, and a deleted
    temporary directory frees its inode for the next one. A test that damages an index and expects the next
    open to rebuild it would otherwise be skipped by the mark an earlier test's file left.
    """
    fts5_health._verified.clear()
    yield
    fts5_health._verified.clear()


@pytest.fixture
def temp_wiki_dir(tmp_path: Path) -> Path:
    """Create temporary wiki directory."""
    wiki_dir = tmp_path / "test-wiki"
    return wiki_dir


@pytest.fixture
def wiki_structure(temp_wiki_dir: Path) -> WikiStructure:
    """Create WikiStructure instance."""
    structure = WikiStructure(temp_wiki_dir)
    structure.ensure_structure()
    return structure


@pytest.fixture
def mock_llm() -> MagicMock:
    """Create mock LLM."""
    llm = MagicMock()
    llm.ainvoke = AsyncMock()
    return llm


@pytest.fixture
def wiki_tools(
    mock_llm: MagicMock,
    wiki_structure: WikiStructure,
) -> list[BaseTool]:
    """Create agent-facing wiki tools."""
    config = WikiConfig()
    compiler = WikiCompiler(mock_llm, wiki_structure, config)
    query_engine = WikiQueryEngine(mock_llm, wiki_structure, config)
    return create_wiki_tools(compiler, query_engine, wiki_structure)
