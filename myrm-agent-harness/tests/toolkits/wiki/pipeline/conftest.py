"""Fixtures shared by the wiki pipeline tests."""

from __future__ import annotations

from pathlib import Path

import pytest

from myrm_agent_harness.toolkits.wiki.core.structure import WikiStructure


@pytest.fixture
def temp_structure(tmp_path: Path) -> WikiStructure:
    """An empty vault rooted at the test's temporary directory."""
    structure = WikiStructure(base_dir=tmp_path)
    structure.ensure_structure()
    return structure
