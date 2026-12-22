from __future__ import annotations

from pathlib import Path

import pytest

from myrm_agent_harness.toolkits.acp.drivers import DriverSpec
from myrm_agent_harness.toolkits.acp.toolchains.manager import IsolatedToolchainManager
from tests.toolkits.acp.adapter_engine import add_to_registry


@pytest.fixture
def manager(tmp_path: Path) -> IsolatedToolchainManager:
    """A manager whose Node.js is already in place, so only npm and what follows it is under test."""
    toolchain = IsolatedToolchainManager(tmp_path / "toolchain")
    (toolchain.node_dir / "bin").mkdir(parents=True)
    (toolchain.node_dir / "bin" / "node").touch()
    return toolchain


@pytest.fixture
def adapter_engine(monkeypatch: pytest.MonkeyPatch) -> DriverSpec:
    """The registry with the adapter test contract among the known agents, for the length of one test."""
    return add_to_registry(monkeypatch)
