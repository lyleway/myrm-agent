"""The first install a person gets, run for real: the portable Node comes from nodejs.org and npm installs each agent of
the registry with it, on a computer whose PATH has no Node and no agent of its own.

The manager's unit tests stand a local server in for the network and for npm; this is where the real download, the real
packages and the real ``--version`` meet. What passes here passes on a computer that has never had Node: the CLI the
manager installed starts with ``#!/usr/bin/env node``, so it only runs because the launch environment puts the managed
Node first, and the detector that tells the person an agent is installed finds it in the same directory the installer
wrote to.

Run with ``-m integration``. It needs the network and no credential; a failure here is a first run that fails for a
person, so a missing network is a failure, not a skip.
"""

from __future__ import annotations

import os
import shutil
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

from myrm_agent_harness.toolkits.acp.core.backend_detector import BackendDetector
from myrm_agent_harness.toolkits.acp.drivers import known_backends
from myrm_agent_harness.toolkits.acp.toolchains.manager import (
    NODE_VERSION,
    TOOLCHAIN_DIR_ENV,
    IsolatedToolchainManager,
)

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(sys.platform == "win32", reason="isolated toolchains are POSIX only"),
]


@pytest.fixture(scope="module")
def toolchain_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """One directory for every agent, as on a person's computer: the first install brings the Node, the rest reuse it."""
    return tmp_path_factory.mktemp("toolchain")


@pytest.fixture(autouse=True)
def computer_without_node(
    monkeypatch: pytest.MonkeyPatch, tmp_path_factory: pytest.TempPathFactory, toolchain_dir: Path
) -> Iterator[None]:
    """A PATH without a Node or an agent, the toolchain in its own directory, npm's cache out of the user's home."""
    holds_one = {"node", *known_backends()}
    kept = [
        entry
        for entry in os.environ.get("PATH", "").split(os.pathsep)
        if entry and not any((Path(entry) / name).exists() for name in holds_one)
    ]
    monkeypatch.setenv("PATH", os.pathsep.join(kept))
    monkeypatch.setenv(TOOLCHAIN_DIR_ENV, str(toolchain_dir))
    monkeypatch.setenv("npm_config_cache", str(tmp_path_factory.getbasetemp() / "npm-cache"))
    assert shutil.which("node") is None
    yield
    BackendDetector.invalidate_shared_cache()


@pytest.mark.timeout(900)
@pytest.mark.parametrize("backend", known_backends())
async def test_each_agent_installs_and_is_found_on_a_computer_without_node(backend: str, toolchain_dir: Path) -> None:
    progress = [line async for line in IsolatedToolchainManager().install_backend(backend)]

    assert progress[-1].startswith(f"Successfully installed {backend} ")
    assert (toolchain_dir / f"node-{NODE_VERSION}" / "bin" / "node").is_file()

    detected = {item.name: item for item in await BackendDetector().detect(refresh=True)}
    assert backend in detected, "the detector does not find what the installer wrote"
    assert Path(detected[backend].path) == toolchain_dir / "bin" / backend
    version = detected[backend].version
    assert version, "the installed CLI does not start under the launch environment"
    assert progress[-1].endswith(version)
