from __future__ import annotations

from pathlib import Path

import pytest

from myrm_agent_harness.toolkits.acp.toolchains.manager import IsolatedToolchainManager


@pytest.fixture
def manager(tmp_path: Path) -> IsolatedToolchainManager:
    """A manager whose Node.js is already in place, so only npm and what follows it is under test."""
    toolchain = IsolatedToolchainManager(tmp_path / "toolchain")
    (toolchain.node_dir / "bin").mkdir(parents=True)
    (toolchain.node_dir / "bin" / "node").touch()
    return toolchain
