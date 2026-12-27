"""Shared chat fixtures are registered at the top-level ``tests/conftest.py``."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from langchain_core.messages import AIMessage

from app.services.wiki.memory_to_wiki import MemoryToWikiArchiver


@pytest.fixture
def wiki_archiver(tmp_path: Path) -> MemoryToWikiArchiver:
    llm = MagicMock()
    llm.ainvoke = AsyncMock(return_value=AIMessage(content="[]"))
    return MemoryToWikiArchiver(llm=llm, wiki_dir=str(tmp_path / "wiki"))
