"""Shared fixtures for browser tests."""

from __future__ import annotations

import atexit
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from myrm_agent_harness.toolkits.browser.pool import GlobalBrowserPool
from myrm_agent_harness.toolkits.browser.session_vault import SessionVault
from myrm_agent_harness.toolkits.browser.session_vault.backends import FileVaultBackend
from myrm_agent_harness.toolkits.browser.session_vault.backends.file_backend import load_or_create_key
from tests.toolkits.browser._session_persistence_support import loopback_server

if TYPE_CHECKING:
    from tests.toolkits.browser._stamped_processes import StampedProcesses


@pytest.fixture
def stamped_processes() -> Iterator[StampedProcesses]:
    """Real child processes carrying a chosen ownership stamp; every one is killed at teardown."""
    from tests.toolkits.browser._stamped_processes import StampedProcesses

    with StampedProcesses() as processes:
        yield processes


@pytest.fixture(scope="module")
def http_origin() -> Iterator[str]:
    """Threaded loopback HTTP server serving a minimal HTML page."""
    with loopback_server() as origin:
        yield origin


@pytest.fixture(scope="module")
async def browser_pool() -> GlobalBrowserPool:
    """Real browser pool — one Chromium, warmed up once for the whole module."""
    pool = GlobalBrowserPool(max_browsers=1)
    await pool.warmup(browsers=1, pages_per_context=2)
    yield pool
    await pool.shutdown()


@pytest.fixture
def vault_dir(tmp_path: Path) -> Path:
    return tmp_path / "session_vault"


@pytest.fixture
def vault_key(tmp_path: Path) -> bytes:
    return load_or_create_key(tmp_path / "vault.key")


@pytest.fixture
def session_vault(vault_dir: Path, vault_key: bytes) -> SessionVault:
    return SessionVault(FileVaultBackend(vault_dir), vault_key)


def _cleanup_browser_child_processes() -> None:
    from tests.support.browser_process_cleanup import terminate_browser_processes_in_tree

    terminate_browser_processes_in_tree()


atexit.register(_cleanup_browser_child_processes)
