"""Fixtures of the shadow git store tests: a store in a temporary directory and a small workspace to snapshot.

[POS]
Test support for ``agent/file_snapshot/shadow_git``. The store needs a ``git`` executable, so a test that asks for it
skips on a machine without one, while the tests of the pure text functions run everywhere.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from myrm_agent_harness.agent.file_snapshot.shadow_git_store import ShadowGitSnapshotStore


@pytest.fixture
def store(tmp_path: Path) -> ShadowGitSnapshotStore:
    if shutil.which("git") is None:
        pytest.skip("git not found")
    return ShadowGitSnapshotStore(store_path=tmp_path / "snapshots")


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    """Two files, one of them in a subdirectory."""
    ws = tmp_path / "workspace"
    ws.mkdir()
    (ws / "hello.py").write_text("print('hello')\n")
    (ws / "sub").mkdir()
    (ws / "sub" / "data.txt").write_text("some data\n")
    return ws
