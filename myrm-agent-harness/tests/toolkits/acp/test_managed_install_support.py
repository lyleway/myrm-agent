"""Which hosts the managed install runs on: the ones the toolchain has a Node.js build to download for.

A host outside that set is told so before anything is downloaded, and a UI asks ``managed_install_supported`` to offer
the npm command instead of an install button that can only fail. Patching the platform keeps these cases the same on
every host, Windows included.
"""

from __future__ import annotations

import platform
from pathlib import Path

import pytest

from myrm_agent_harness.toolkits.acp.toolchains import (
    IsolatedToolchainManager,
    ToolchainError,
    managed_install_supported,
)

HOSTS = [("Darwin", True), ("Linux", True), ("Windows", False), ("FreeBSD", False)]


@pytest.fixture
def host(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    monkeypatch.setattr(platform, "machine", lambda: "x86_64")
    return monkeypatch


@pytest.mark.parametrize(("system", "supported"), HOSTS)
def test_the_managed_install_is_reported_for_the_hosts_it_runs_on(
    host: pytest.MonkeyPatch, system: str, supported: bool
) -> None:
    host.setattr(platform, "system", lambda: system)

    assert managed_install_supported() is supported


@pytest.mark.parametrize(("system", "supported"), HOSTS)
def test_the_install_refuses_exactly_the_hosts_it_reports_as_unsupported(
    host: pytest.MonkeyPatch, tmp_path: Path, system: str, supported: bool
) -> None:
    host.setattr(platform, "system", lambda: system)
    manager = IsolatedToolchainManager(base_dir=tmp_path)

    if supported:
        assert manager._get_node_download_url().startswith("https://nodejs.org/dist/")
    else:
        with pytest.raises(ToolchainError, match="Unsupported OS"):
            manager._get_node_download_url()
