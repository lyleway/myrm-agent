"""Shared fixtures for the skill market tests."""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from myrm_agent_harness.agent.skills.market.service import BaseSkillMarketService


@pytest.fixture
def quarantine_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Redirect the system temp directory, where the install pipeline stages its quarantines, to an empty directory."""
    root = tmp_path / "tmp"
    root.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(root))
    return root


@pytest.fixture
def service() -> BaseSkillMarketService:
    return BaseSkillMarketService()
